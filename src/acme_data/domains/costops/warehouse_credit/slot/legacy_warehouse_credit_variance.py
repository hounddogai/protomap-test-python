"""Legacy warehouse credit variances: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyWarehouseCreditVarianceStatus(StrEnum):
    """Where a legacy warehouse credit variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyWarehouseCreditVariance:
    """One legacy warehouse credit variance, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    reviewer: str
    timezone: str
    schema_version: int
    tags: list[str]
    feature_name: str
    status: LegacyWarehouseCreditVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyWarehouseCreditVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyWarehouseCreditVarianceStatus) -> bool:
        match self.status:
            case LegacyWarehouseCreditVarianceStatus.REQUESTED:
                return next_ == LegacyWarehouseCreditVarianceStatus.GRANTED
            case LegacyWarehouseCreditVarianceStatus.GRANTED:
                return next_ == LegacyWarehouseCreditVarianceStatus.REVOKED
            case LegacyWarehouseCreditVarianceStatus.REVOKED:
                return next_ == LegacyWarehouseCreditVarianceStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyWarehouseCreditVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy warehouse credit variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> LegacyWarehouseCreditVariance:
        return LegacyWarehouseCreditVariance(
            code=self.code,
            title=self.title,
            channel=self.channel,
            reviewer=self.reviewer,
            timezone=self.timezone,
            schema_version=self.schema_version,
            tags=self.tags,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_warehouse_credit_variance(code: str, title: str) -> LegacyWarehouseCreditVariance:
    """Starts a legacy warehouse credit variance in status requested."""
    return LegacyWarehouseCreditVariance(
        code=code,
        title=title,
        channel="",
        reviewer="",
        timezone="",
        schema_version=0,
        tags=[],
        feature_name="",
        status=LegacyWarehouseCreditVarianceStatus.REQUESTED,
    )


class LegacyWarehouseCreditVarianceRule(Protocol):
    """A rule a legacy warehouse credit variance must pass. Check returns its problems, or none."""

    def check(self, item: LegacyWarehouseCreditVariance) -> list[str]: ...


@dataclass
class LegacyWarehouseCreditVarianceCodePrefixRule:
    prefix: str

    def check(self, item: LegacyWarehouseCreditVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyWarehouseCreditVarianceRequiredTitleRule:
    message: str

    def check(self, item: LegacyWarehouseCreditVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditVarianceChannelLengthRule:
    max_length: int

    def check(self, item: LegacyWarehouseCreditVariance) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyWarehouseCreditVarianceValidator:
    """Runs every rule of a legacy warehouse credit variance."""

    rules: list[LegacyWarehouseCreditVarianceRule]

    def validate(self, item: LegacyWarehouseCreditVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyWarehouseCreditVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyWarehouseCreditVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_warehouse_credit_variance_validator() -> LegacyWarehouseCreditVarianceValidator:
    return LegacyWarehouseCreditVarianceValidator(
        rules=[LegacyWarehouseCreditVarianceCodePrefixRule(prefix="OPS"), LegacyWarehouseCreditVarianceRequiredTitleRule(message="legacy warehouse credit variance needs this field"), LegacyWarehouseCreditVarianceChannelLengthRule(max_length=86400)],
    )


class LegacyWarehouseCreditVarianceStore(Protocol):
    """Keeps legacy warehouse credit variances by code."""

    def find(self, code: str) -> LegacyWarehouseCreditVariance | None: ...

    def save(self, item: LegacyWarehouseCreditVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyWarehouseCreditVariance]: ...


@dataclass
class MemoryLegacyWarehouseCreditVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyWarehouseCreditVariance]
    order: list[str]

    def find(self, code: str) -> LegacyWarehouseCreditVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyWarehouseCreditVariance) -> None:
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

    def list(self) -> list[LegacyWarehouseCreditVariance]:
        out: list[LegacyWarehouseCreditVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_warehouse_credit_variance_store() -> LegacyWarehouseCreditVarianceStore:
    return MemoryLegacyWarehouseCreditVarianceStore(items={}, order=[])


@dataclass
class CachedLegacyWarehouseCreditVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyWarehouseCreditVarianceStore
    entries: dict[str, LegacyWarehouseCreditVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyWarehouseCreditVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyWarehouseCreditVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyWarehouseCreditVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyWarehouseCreditVariance]:
        return self.inner.list()


def new_cached_legacy_warehouse_credit_variance_store(
    inner: MemoryLegacyWarehouseCreditVarianceStore,
    ttl: int,
    clock: Clock,
) -> LegacyWarehouseCreditVarianceStore:
    return CachedLegacyWarehouseCreditVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyWarehouseCreditVarianceQuery:
    """Selects legacy warehouse credit variances. Empty fields match all."""

    channel: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyWarehouseCreditVariance) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyWarehouseCreditVariance]) -> list[LegacyWarehouseCreditVariance]:
        matched: list[LegacyWarehouseCreditVariance] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_warehouse_credit_variances(
    store: LegacyWarehouseCreditVarianceStore,
    query: LegacyWarehouseCreditVarianceQuery,
) -> list[LegacyWarehouseCreditVariance]:
    return query.apply(store.list())


@dataclass
class LegacyWarehouseCreditVarianceView:
    """How screens and exports show a legacy warehouse credit variance."""

    code_text: str
    title: str
    channel_text: str
    reviewer_text: str
    timezone: str
    schema_version_text: str
    feature_name_text: str
    status_label: str


def to_legacy_warehouse_credit_variance_view(
    item: LegacyWarehouseCreditVariance,
) -> LegacyWarehouseCreditVarianceView:
    return LegacyWarehouseCreditVarianceView(
        code_text=item.code,
        title=truncate(item.title, 40),
        channel_text=item.channel,
        reviewer_text=item.reviewer,
        timezone=item.timezone,
        schema_version_text=str(item.schema_version),
        feature_name_text=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_warehouse_credit_variance_views(
    items: list[LegacyWarehouseCreditVariance],
) -> list[LegacyWarehouseCreditVarianceView]:
    views: list[LegacyWarehouseCreditVarianceView] = []
    for item in items:
        views.append(to_legacy_warehouse_credit_variance_view(item))
    return views


def sum_legacy_warehouse_credit_variance_view(view: LegacyWarehouseCreditVarianceView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_schema_version)


@dataclass
class LegacyWarehouseCreditVarianceReport:
    """Totals of legacy warehouse credit variances by channel."""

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


def build_legacy_warehouse_credit_variance_report(
    title: str,
    items: list[LegacyWarehouseCreditVariance],
    clock: Clock,
) -> LegacyWarehouseCreditVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyWarehouseCreditVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyWarehouseCreditVarianceManager:
    """Moves legacy warehouse credit variances through their life cycle and keeps a journal of what it did."""

    store: LegacyWarehouseCreditVarianceStore
    validator: LegacyWarehouseCreditVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy warehouse credit variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyWarehouseCreditVarianceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy warehouse credit variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyWarehouseCreditVarianceStatus.EXPIRED)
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


def new_legacy_warehouse_credit_variance_manager(
    store: LegacyWarehouseCreditVarianceStore,
    clock: Clock,
) -> LegacyWarehouseCreditVarianceManager:
    return LegacyWarehouseCreditVarianceManager(
        store=store,
        validator=default_legacy_warehouse_credit_variance_validator(),
        clock=clock,
        journal=[],
    )


def legacy_warehouse_credit_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_legacy_warehouse_credit_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_warehouse_credit_variance(score: float) -> str:
    """Names the band a legacy warehouse credit variance score falls in."""
    if score < 13.6:
        return "critical"
    if score < 83.5:
        return "minimal"
    if score < 83.7:
        return "ok"
    if score < 83.9:
        return "low"
    return "elevated"
