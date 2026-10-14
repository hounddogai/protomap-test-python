"""Legacy check run policies: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyCheckRunPolicyStatus(StrEnum):
    """Where a legacy check run policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyCheckRunPolicy:
    """A legacy check run policy. Its code is unique within a tenant."""

    code: str
    name: str
    active: bool
    currency: str
    unit: str
    window_days: int
    cost: float
    threshold: float
    bytes_scanned: int
    feature_name: str
    status: LegacyCheckRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCheckRunPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyCheckRunPolicyStatus) -> bool:
        match self.status:
            case LegacyCheckRunPolicyStatus.PLANNED:
                match next_:
                    case LegacyCheckRunPolicyStatus.IN_PROGRESS | LegacyCheckRunPolicyStatus.COMPLETED:
                        return True
                return False
            case LegacyCheckRunPolicyStatus.SCHEDULED:
                return next_ == LegacyCheckRunPolicyStatus.COMPLETED
            case LegacyCheckRunPolicyStatus.IN_PROGRESS:
                return next_ == LegacyCheckRunPolicyStatus.COMPLETED or next_ == LegacyCheckRunPolicyStatus.CANCELLED
            case LegacyCheckRunPolicyStatus.COMPLETED:
                match next_:
                    case LegacyCheckRunPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCheckRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy check run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy check run policy'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.window_days) * self.threshold, 2)

    def copy(self) -> LegacyCheckRunPolicy:
        return LegacyCheckRunPolicy(
            code=self.code,
            name=self.name,
            active=self.active,
            currency=self.currency,
            unit=self.unit,
            window_days=self.window_days,
            cost=self.cost,
            threshold=self.threshold,
            bytes_scanned=self.bytes_scanned,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_check_run_policy(code: str, name: str) -> LegacyCheckRunPolicy:
    """Starts a legacy check run policy in status planned."""
    return LegacyCheckRunPolicy(
        code=code,
        name=name,
        active=False,
        currency="",
        unit="",
        window_days=0,
        cost=0.0,
        threshold=0.0,
        bytes_scanned=0,
        feature_name="",
        status=LegacyCheckRunPolicyStatus.PLANNED,
    )


class LegacyCheckRunPolicyRule(Protocol):
    """A rule a legacy check run policy must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCheckRunPolicy) -> list[str]: ...


@dataclass
class LegacyCheckRunPolicyRequiredCodeRule:
    message: str

    def check(self, item: LegacyCheckRunPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCheckRunPolicyRequiredUnitRule:
    message: str

    def check(self, item: LegacyCheckRunPolicy) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCheckRunPolicyCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCheckRunPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCheckRunPolicyThresholdRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCheckRunPolicy) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCheckRunPolicyValidator:
    """Runs every rule of a legacy check run policy."""

    rules: list[LegacyCheckRunPolicyRule]

    def validate(self, item: LegacyCheckRunPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCheckRunPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCheckRunPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_check_run_policy_validator() -> LegacyCheckRunPolicyValidator:
    return LegacyCheckRunPolicyValidator(
        rules=[LegacyCheckRunPolicyRequiredCodeRule(message="legacy check run policy needs a value"), LegacyCheckRunPolicyRequiredUnitRule(message="legacy check run policy needs this field"), LegacyCheckRunPolicyCodePrefixRule(prefix="REF"), LegacyCheckRunPolicyThresholdRangeRule(min=1.4, max=514.4)],
    )


class LegacyCheckRunPolicyStore(Protocol):
    """Keeps legacy check run policies by code."""

    def find(self, code: str) -> LegacyCheckRunPolicy | None: ...

    def save(self, item: LegacyCheckRunPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCheckRunPolicy]: ...


@dataclass
class MemoryLegacyCheckRunPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCheckRunPolicy]
    order: list[str]

    def find(self, code: str) -> LegacyCheckRunPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCheckRunPolicy) -> None:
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

    def list(self) -> list[LegacyCheckRunPolicy]:
        out: list[LegacyCheckRunPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_check_run_policy_store() -> LegacyCheckRunPolicyStore:
    return MemoryLegacyCheckRunPolicyStore(items={}, order=[])


@dataclass
class CachedLegacyCheckRunPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCheckRunPolicyStore
    entries: dict[str, LegacyCheckRunPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCheckRunPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCheckRunPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCheckRunPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCheckRunPolicy]:
        return self.inner.list()


def new_cached_legacy_check_run_policy_store(
    inner: MemoryLegacyCheckRunPolicyStore,
    ttl: int,
    clock: Clock,
) -> LegacyCheckRunPolicyStore:
    return CachedLegacyCheckRunPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCheckRunPolicyQuery:
    """Selects legacy check run policies. Empty fields match all."""

    unit: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCheckRunPolicy) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCheckRunPolicy]) -> list[LegacyCheckRunPolicy]:
        matched: list[LegacyCheckRunPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_check_run_policies(
    store: LegacyCheckRunPolicyStore,
    query: LegacyCheckRunPolicyQuery,
) -> list[LegacyCheckRunPolicy]:
    return query.apply(store.list())


@dataclass
class LegacyCheckRunPolicyView:
    """How screens and exports show a legacy check run policy."""

    code: str
    name: str
    active: str
    currency_text: str
    unit_text: str
    window_days: str
    cost_text: str
    threshold_text: str
    bytes_scanned: str
    feature_name: str
    status_label: str


def to_legacy_check_run_policy_view(item: LegacyCheckRunPolicy) -> LegacyCheckRunPolicyView:
    return LegacyCheckRunPolicyView(
        code=item.code,
        name=truncate(item.name, 80),
        active=f"{item.active}",
        currency_text=item.currency,
        unit_text=item.unit,
        window_days=str(item.window_days),
        cost_text=format(item.cost, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        feature_name=truncate(item.feature_name, 64),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_check_run_policy_views(items: list[LegacyCheckRunPolicy]) -> list[LegacyCheckRunPolicyView]:
    views: list[LegacyCheckRunPolicyView] = []
    for item in items:
        views.append(to_legacy_check_run_policy_view(item))
    return views


def sum_legacy_check_run_policy_view(view: LegacyCheckRunPolicyView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_cost = float(view.cost_text)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_window_days) + parsed_cost + parsed_threshold


@dataclass
class LegacyCheckRunPolicyReport:
    """Totals of legacy check run policies by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_legacy_check_run_policy_report(
    title: str,
    items: list[LegacyCheckRunPolicy],
    clock: Clock,
) -> LegacyCheckRunPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyCheckRunPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyCheckRunPolicyService:
    """Moves legacy check run policies through their life cycle and keeps a journal of what it did."""

    store: LegacyCheckRunPolicyStore
    validator: LegacyCheckRunPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCheckRunPolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy check run policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCheckRunPolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_legacy_check_run_policy_service(
    store: LegacyCheckRunPolicyStore,
    clock: Clock,
) -> LegacyCheckRunPolicyService:
    return LegacyCheckRunPolicyService(
        store=store,
        validator=default_legacy_check_run_policy_validator(),
        clock=clock,
        journal=[],
    )


def legacy_check_run_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42978.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42978.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_check_run_policy_code(code: str) -> str:
    """Puts a legacy check run policy code in its canonical LCRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCRP-"):
        return clean
    return f"LCRP-{clean.replace(' ', '-')}"
