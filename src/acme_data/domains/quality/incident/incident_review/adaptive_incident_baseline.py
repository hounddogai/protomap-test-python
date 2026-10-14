"""Adaptive incident baselines: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.cycle.manual_quarantine_policy import ManualQuarantinePolicy
from acme_data.domains.quality.quarantine.cycle.weighted_quarantine_cycle import classify_weighted_quarantine_cycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveIncidentBaselineStatus(StrEnum):
    """Where a adaptive incident baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveIncidentBaseline:
    """The record of a adaptive incident baseline and its current status."""

    code: str
    name: str
    accuracy: float
    active: bool
    external_ref: str
    column: str
    channel: str
    feature_name: str
    watermark: int
    status: AdaptiveIncidentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveIncidentBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveIncidentBaselineStatus) -> bool:
        match self.status:
            case AdaptiveIncidentBaselineStatus.PROPOSED:
                match next_:
                    case AdaptiveIncidentBaselineStatus.APPROVED | AdaptiveIncidentBaselineStatus.REJECTED:
                        return True
                return False
            case AdaptiveIncidentBaselineStatus.APPROVED:
                match next_:
                    case AdaptiveIncidentBaselineStatus.REJECTED | AdaptiveIncidentBaselineStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveIncidentBaselineStatus.REJECTED:
                return next_ == AdaptiveIncidentBaselineStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveIncidentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive incident baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(float(self.watermark) * self.accuracy, 2)

    def copy(self) -> AdaptiveIncidentBaseline:
        return AdaptiveIncidentBaseline(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            active=self.active,
            external_ref=self.external_ref,
            column=self.column,
            channel=self.channel,
            feature_name=self.feature_name,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_incident_baseline(code: str, name: str) -> AdaptiveIncidentBaseline:
    """Starts a adaptive incident baseline in status proposed."""
    return AdaptiveIncidentBaseline(
        code=code,
        name=name,
        accuracy=0.0,
        active=False,
        external_ref="",
        column="",
        channel="",
        feature_name="",
        watermark=0,
        status=AdaptiveIncidentBaselineStatus.PROPOSED,
    )


class AdaptiveIncidentBaselineRule(Protocol):
    """A rule a adaptive incident baseline must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveIncidentBaseline) -> list[str]: ...


@dataclass
class AdaptiveIncidentBaselineExternalRefLengthRule:
    max_length: int

    def check(self, item: AdaptiveIncidentBaseline) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveIncidentBaselineNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveIncidentBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveIncidentBaselineActiveGuardRule:
    limit: float

    def check(self, item: AdaptiveIncidentBaseline) -> list[str]:
        if item.active and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while active"]
        return []


@dataclass
class AdaptiveIncidentBaselineCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveIncidentBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveIncidentBaselineRequiredNameRule:
    message: str

    def check(self, item: AdaptiveIncidentBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveIncidentBaselineRequiredColumnRule:
    message: str

    def check(self, item: AdaptiveIncidentBaseline) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveIncidentBaselineValidator:
    """Runs every rule of a adaptive incident baseline."""

    rules: list[AdaptiveIncidentBaselineRule]

    def validate(self, item: AdaptiveIncidentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveIncidentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveIncidentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_incident_baseline_validator() -> AdaptiveIncidentBaselineValidator:
    return AdaptiveIncidentBaselineValidator(
        rules=[AdaptiveIncidentBaselineExternalRefLengthRule(max_length=255), AdaptiveIncidentBaselineNameLengthRule(max_length=64), AdaptiveIncidentBaselineActiveGuardRule(limit=9.7), AdaptiveIncidentBaselineCodePrefixRule(prefix="X"), AdaptiveIncidentBaselineRequiredNameRule(message="adaptive incident baseline needs an entry"), AdaptiveIncidentBaselineRequiredColumnRule(message="adaptive incident baseline needs an entry")],
    )


class AdaptiveIncidentBaselineStore(Protocol):
    """Keeps adaptive incident baselines by code."""

    def find(self, code: str) -> AdaptiveIncidentBaseline | None: ...

    def save(self, item: AdaptiveIncidentBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveIncidentBaseline]: ...


@dataclass
class MemoryAdaptiveIncidentBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveIncidentBaseline]
    order: list[str]

    def find(self, code: str) -> AdaptiveIncidentBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveIncidentBaseline) -> None:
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

    def list(self) -> list[AdaptiveIncidentBaseline]:
        out: list[AdaptiveIncidentBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_incident_baseline_store() -> AdaptiveIncidentBaselineStore:
    return MemoryAdaptiveIncidentBaselineStore(items={}, order=[])


@dataclass
class CachedAdaptiveIncidentBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveIncidentBaselineStore
    entries: dict[str, AdaptiveIncidentBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveIncidentBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveIncidentBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveIncidentBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveIncidentBaseline]:
        return self.inner.list()


def new_cached_adaptive_incident_baseline_store(
    inner: MemoryAdaptiveIncidentBaselineStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveIncidentBaselineStore:
    return CachedAdaptiveIncidentBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveIncidentBaselineQuery:
    """Selects adaptive incident baselines. Empty fields match all."""

    channel: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveIncidentBaseline) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveIncidentBaseline]) -> list[AdaptiveIncidentBaseline]:
        matched: list[AdaptiveIncidentBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_incident_baselines(
    store: AdaptiveIncidentBaselineStore,
    query: AdaptiveIncidentBaselineQuery,
) -> list[AdaptiveIncidentBaseline]:
    return query.apply(store.list())


@dataclass
class AdaptiveIncidentBaselineReport:
    """Totals of adaptive incident baselines by channel."""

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


def build_adaptive_incident_baseline_report(
    title: str,
    items: list[AdaptiveIncidentBaseline],
    clock: Clock,
) -> AdaptiveIncidentBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveIncidentBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveIncidentBaselineService:
    """Moves adaptive incident baselines through their life cycle and keeps a journal of what it did."""

    store: AdaptiveIncidentBaselineStore
    validator: AdaptiveIncidentBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive incident baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveIncidentBaselineStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive incident baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveIncidentBaselineStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_adaptive_incident_baseline_service(
    store: AdaptiveIncidentBaselineStore,
    clock: Clock,
) -> AdaptiveIncidentBaselineService:
    return AdaptiveIncidentBaselineService(
        store=store,
        validator=default_adaptive_incident_baseline_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_incident_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7029.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7029.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_incident_baseline_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def adaptive_incident_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_incident_baseline_code(code: str) -> str:
    """Puts a adaptive incident baseline code in its canonical AIB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AIB-"):
        return clean
    return f"AIB-{clean.replace(' ', '-')}"


def summarize_manual_quarantine_policies_for_baseline(items: list[ManualQuarantinePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_adaptive_incident_baselines_from_policy(
    items: list[ManualQuarantinePolicy],
) -> list[AdaptiveIncidentBaseline]:
    out: list[AdaptiveIncidentBaseline] = []
    for item in items:
        derived = new_adaptive_incident_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_adaptive_incident_baseline(item: AdaptiveIncidentBaseline) -> str:
    return classify_weighted_quarantine_cycle(item.net_value())
