"""Global warehouse credit manifests: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.bundle.rolling_budget_adjustment import RollingBudgetAdjustment
from acme_data.domains.costops.budget.bundle.weighted_budget_bundle import normalize_weighted_budget_bundle_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalWarehouseCreditManifestStatus(StrEnum):
    """Where a global warehouse credit manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalWarehouseCreditManifest:
    """A global warehouse credit manifest as the warehouse credit team keeps it."""

    code: str
    label: str
    description: str
    expires_at: int
    maximum: float
    status: GlobalWarehouseCreditManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalWarehouseCreditManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalWarehouseCreditManifestStatus) -> bool:
        match self.status:
            case GlobalWarehouseCreditManifestStatus.PROPOSED:
                return next_ == GlobalWarehouseCreditManifestStatus.APPROVED or next_ == GlobalWarehouseCreditManifestStatus.REJECTED
            case GlobalWarehouseCreditManifestStatus.APPROVED:
                match next_:
                    case GlobalWarehouseCreditManifestStatus.REJECTED | GlobalWarehouseCreditManifestStatus.WITHDRAWN:
                        return True
                return False
            case GlobalWarehouseCreditManifestStatus.REJECTED:
                match next_:
                    case GlobalWarehouseCreditManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalWarehouseCreditManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global warehouse credit manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.expires_at) - self.maximum, 2)

    def copy(self) -> GlobalWarehouseCreditManifest:
        return GlobalWarehouseCreditManifest(
            code=self.code,
            label=self.label,
            description=self.description,
            expires_at=self.expires_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_warehouse_credit_manifest(code: str, label: str) -> GlobalWarehouseCreditManifest:
    """Starts a global warehouse credit manifest in status proposed."""
    return GlobalWarehouseCreditManifest(
        code=code,
        label=label,
        description="",
        expires_at=0,
        maximum=0.0,
        status=GlobalWarehouseCreditManifestStatus.PROPOSED,
    )


class GlobalWarehouseCreditManifestRule(Protocol):
    """A rule a global warehouse credit manifest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalWarehouseCreditManifest) -> list[str]: ...


@dataclass
class GlobalWarehouseCreditManifestCodePrefixRule:
    prefix: str

    def check(self, item: GlobalWarehouseCreditManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalWarehouseCreditManifestCodeLengthRule:
    max_length: int

    def check(self, item: GlobalWarehouseCreditManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalWarehouseCreditManifestRequiredLabelRule:
    message: str

    def check(self, item: GlobalWarehouseCreditManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalWarehouseCreditManifestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalWarehouseCreditManifest) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalWarehouseCreditManifestValidator:
    """Runs every rule of a global warehouse credit manifest."""

    rules: list[GlobalWarehouseCreditManifestRule]

    def validate(self, item: GlobalWarehouseCreditManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalWarehouseCreditManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalWarehouseCreditManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_warehouse_credit_manifest_validator() -> GlobalWarehouseCreditManifestValidator:
    return GlobalWarehouseCreditManifestValidator(
        rules=[GlobalWarehouseCreditManifestCodePrefixRule(prefix="X"), GlobalWarehouseCreditManifestCodeLengthRule(max_length=3600), GlobalWarehouseCreditManifestRequiredLabelRule(message="global warehouse credit manifest needs this field"), GlobalWarehouseCreditManifestExpiresAtRangeRule(min=120, max=3600)],
    )


class GlobalWarehouseCreditManifestStore(Protocol):
    """Keeps global warehouse credit manifests by code."""

    def find(self, code: str) -> GlobalWarehouseCreditManifest | None: ...

    def save(self, item: GlobalWarehouseCreditManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalWarehouseCreditManifest]: ...


@dataclass
class MemoryGlobalWarehouseCreditManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalWarehouseCreditManifest]
    order: list[str]

    def find(self, code: str) -> GlobalWarehouseCreditManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalWarehouseCreditManifest) -> None:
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

    def list(self) -> list[GlobalWarehouseCreditManifest]:
        out: list[GlobalWarehouseCreditManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_warehouse_credit_manifest_store() -> GlobalWarehouseCreditManifestStore:
    return MemoryGlobalWarehouseCreditManifestStore(items={}, order=[])


@dataclass
class CachedGlobalWarehouseCreditManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalWarehouseCreditManifestStore
    entries: dict[str, GlobalWarehouseCreditManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalWarehouseCreditManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalWarehouseCreditManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalWarehouseCreditManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalWarehouseCreditManifest]:
        return self.inner.list()


def new_cached_global_warehouse_credit_manifest_store(
    inner: MemoryGlobalWarehouseCreditManifestStore,
    ttl: int,
    clock: Clock,
) -> GlobalWarehouseCreditManifestStore:
    return CachedGlobalWarehouseCreditManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalWarehouseCreditManifestQuery:
    """Selects global warehouse credit manifests. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalWarehouseCreditManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalWarehouseCreditManifest]) -> list[GlobalWarehouseCreditManifest]:
        matched: list[GlobalWarehouseCreditManifest] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_warehouse_credit_manifests(
    store: GlobalWarehouseCreditManifestStore,
    query: GlobalWarehouseCreditManifestQuery,
) -> list[GlobalWarehouseCreditManifest]:
    return query.apply(store.list())


@dataclass
class GlobalWarehouseCreditManifestView:
    """How screens and exports show a global warehouse credit manifest."""

    code: str
    label_text: str
    description: str
    expires_at: str
    maximum_text: str
    status_label: str


def to_global_warehouse_credit_manifest_view(
    item: GlobalWarehouseCreditManifest,
) -> GlobalWarehouseCreditManifestView:
    return GlobalWarehouseCreditManifestView(
        code=truncate(item.code, 40),
        label_text=item.label,
        description=item.description,
        expires_at=str(item.expires_at),
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_warehouse_credit_manifest_views(
    items: list[GlobalWarehouseCreditManifest],
) -> list[GlobalWarehouseCreditManifestView]:
    views: list[GlobalWarehouseCreditManifestView] = []
    for item in items:
        views.append(to_global_warehouse_credit_manifest_view(item))
    return views


def sum_global_warehouse_credit_manifest_view(view: GlobalWarehouseCreditManifestView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_expires_at) + parsed_maximum


@dataclass
class GlobalWarehouseCreditManifestReport:
    """Totals of global warehouse credit manifests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_global_warehouse_credit_manifest_report(
    title: str,
    items: list[GlobalWarehouseCreditManifest],
    clock: Clock,
) -> GlobalWarehouseCreditManifestReport:
    groups: dict[str, list[GlobalWarehouseCreditManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalWarehouseCreditManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return GlobalWarehouseCreditManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalWarehouseCreditManifestDesk:
    """Moves global warehouse credit manifests through their life cycle and keeps a journal of what it did."""

    store: GlobalWarehouseCreditManifestStore
    validator: GlobalWarehouseCreditManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global warehouse credit manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalWarehouseCreditManifestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global warehouse credit manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalWarehouseCreditManifestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_warehouse_credit_manifest_desk(
    store: GlobalWarehouseCreditManifestStore,
    clock: Clock,
) -> GlobalWarehouseCreditManifestDesk:
    return GlobalWarehouseCreditManifestDesk(
        store=store,
        validator=default_global_warehouse_credit_manifest_validator(),
        clock=clock,
        journal=[],
    )


def global_warehouse_credit_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_global_warehouse_credit_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_warehouse_credit_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69793.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69793.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_warehouse_credit_manifest(score: float) -> str:
    """Names the band a global warehouse credit manifest score falls in."""
    if score < 31.9:
        return "medium"
    if score < 85.9:
        return "critical"
    return "ok"


def summarize_rolling_budget_adjustments_for_manifest(items: list[RollingBudgetAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_global_warehouse_credit_manifests_from_adjustment(
    items: list[RollingBudgetAdjustment],
) -> list[GlobalWarehouseCreditManifest]:
    out: list[GlobalWarehouseCreditManifest] = []
    for item in items:
        derived = new_global_warehouse_credit_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_global_warehouse_credit_manifest(item: GlobalWarehouseCreditManifest) -> str:
    return normalize_weighted_budget_bundle_code(item.code)
