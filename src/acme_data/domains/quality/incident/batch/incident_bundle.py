"""Incident bundles: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.template.quarantine_entry import QuarantineEntry
from acme_data.domains.quality.quarantine.template.quarantine_policy import normalize_quarantine_policy_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentBundleStatus(StrEnum):
    """Where a incident bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IncidentBundle:
    """The record of a incident bundle and its current status."""

    code: str
    label: str
    checksum: str
    region: str
    null_ratio: float
    title: str
    timezone: str
    row_count: int
    budget: float
    status: IncidentBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentBundleStatus) -> bool:
        match self.status:
            case IncidentBundleStatus.CREATED:
                return next_ == IncidentBundleStatus.VALIDATED
            case IncidentBundleStatus.VALIDATED:
                match next_:
                    case IncidentBundleStatus.RETIRED:
                        return True
                return False
            case IncidentBundleStatus.PUBLISHED:
                match next_:
                    case IncidentBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'incident bundle'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.null_ratio * self.budget, 2)

    def copy(self) -> IncidentBundle:
        return IncidentBundle(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            region=self.region,
            null_ratio=self.null_ratio,
            title=self.title,
            timezone=self.timezone,
            row_count=self.row_count,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_incident_bundle(code: str, label: str) -> IncidentBundle:
    """Starts a incident bundle in status created."""
    return IncidentBundle(
        code=code,
        label=label,
        checksum="",
        region="",
        null_ratio=0.0,
        title="",
        timezone="",
        row_count=0,
        budget=0.0,
        status=IncidentBundleStatus.CREATED,
    )


class IncidentBundleRule(Protocol):
    """A rule a incident bundle must pass. Check returns its problems, or none."""

    def check(self, item: IncidentBundle) -> list[str]: ...


@dataclass
class IncidentBundleCodePrefixRule:
    prefix: str

    def check(self, item: IncidentBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentBundleRowCountRangeRule:
    min: int
    max: int

    def check(self, item: IncidentBundle) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentBundleRequiredCodeRule:
    message: str

    def check(self, item: IncidentBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentBundleAllowedRegionRule:
    allowed: list[str]

    def check(self, item: IncidentBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is inconsistent"]
        return []


@dataclass
class IncidentBundleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: IncidentBundle) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class IncidentBundleCodeLengthRule:
    max_length: int

    def check(self, item: IncidentBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentBundleValidator:
    """Runs every rule of a incident bundle."""

    rules: list[IncidentBundleRule]

    def validate(self, item: IncidentBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_bundle_validator() -> IncidentBundleValidator:
    return IncidentBundleValidator(
        rules=[IncidentBundleCodePrefixRule(prefix="Q"), IncidentBundleRowCountRangeRule(min=120, max=1000), IncidentBundleRequiredCodeRule(message="incident bundle needs a value"), IncidentBundleAllowedRegionRule(allowed=["seasonal", "primary", "primary"]), IncidentBundleNullRatioRangeRule(min=8.6, max=1040.1), IncidentBundleCodeLengthRule(max_length=64)],
    )


class IncidentBundleStore(Protocol):
    """Keeps incident bundles by code."""

    def find(self, code: str) -> IncidentBundle | None: ...

    def save(self, item: IncidentBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentBundle]: ...


@dataclass
class MemoryIncidentBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentBundle]
    order: list[str]

    def find(self, code: str) -> IncidentBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentBundle) -> None:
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

    def list(self) -> list[IncidentBundle]:
        out: list[IncidentBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_bundle_store() -> IncidentBundleStore:
    return MemoryIncidentBundleStore(items={}, order=[])


@dataclass
class CachedIncidentBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentBundleStore
    entries: dict[str, IncidentBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentBundle]:
        return self.inner.list()


def new_cached_incident_bundle_store(
    inner: MemoryIncidentBundleStore,
    ttl: int,
    clock: Clock,
) -> IncidentBundleStore:
    return CachedIncidentBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentBundleQuery:
    """Selects incident bundles. Empty fields match all."""

    region: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentBundle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentBundle]) -> list[IncidentBundle]:
        matched: list[IncidentBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_bundles(store: IncidentBundleStore, query: IncidentBundleQuery) -> list[IncidentBundle]:
    return query.apply(store.list())


@dataclass
class IncidentBundleView:
    """How screens and exports show a incident bundle."""

    code: str
    label: str
    checksum: str
    region: str
    null_ratio: str
    title: str
    timezone: str
    row_count_text: str
    budget_text: str
    status_label: str


def to_incident_bundle_view(item: IncidentBundle) -> IncidentBundleView:
    return IncidentBundleView(
        code=item.code,
        label=item.label,
        checksum=item.checksum,
        region=truncate(item.region, 40),
        null_ratio=format(item.null_ratio, ".2f"),
        title=item.title,
        timezone=item.timezone,
        row_count_text=str(item.row_count),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_incident_bundle_views(items: list[IncidentBundle]) -> list[IncidentBundleView]:
    views: list[IncidentBundleView] = []
    for item in items:
        views.append(to_incident_bundle_view(item))
    return views


def sum_incident_bundle_view(view: IncidentBundleView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_row_count = int(view.row_count_text)
    parsed_budget = float(view.budget_text)
    return parsed_null_ratio + float(parsed_row_count) + parsed_budget


@dataclass
class IncidentBundleReport:
    """Totals of incident bundles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_incident_bundle_report(title: str, items: list[IncidentBundle], clock: Clock) -> IncidentBundleReport:
    groups: dict[str, list[IncidentBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return IncidentBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentBundleManager:
    """Moves incident bundles through their life cycle and keeps a journal of what it did."""

    store: IncidentBundleStore
    validator: IncidentBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_incident_bundle_manager(store: IncidentBundleStore, clock: Clock) -> IncidentBundleManager:
    return IncidentBundleManager(
        store=store,
        validator=default_incident_bundle_validator(),
        clock=clock,
        journal=[],
    )


def classify_incident_bundle(score: float) -> str:
    """Names the band a incident bundle score falls in."""
    if score < 9.6:
        return "elevated"
    if score < 90.2:
        return "medium"
    if score < 91.8:
        return "ok"
    return "watch"


def probe_incident_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_incident_bundle_code(code: str) -> str:
    """Puts a incident bundle code in its canonical IB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IB-"):
        return clean
    return f"IB-{clean.replace(' ', '-')}"


def merge_incident_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_quarantine_entries_for_bundle(items: list[QuarantineEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_incident_bundles_from_entry(items: list[QuarantineEntry]) -> list[IncidentBundle]:
    out: list[IncidentBundle] = []
    for item in items:
        derived = new_incident_bundle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_incident_bundle(item: IncidentBundle) -> str:
    return normalize_quarantine_policy_code(item.code)
