"""Rolling guardrail budgets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingGuardrailBudgetStatus(StrEnum):
    """Where a rolling guardrail budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingGuardrailBudget:
    """A rolling guardrail budget. Its code is unique within a tenant."""

    code: str
    label: str
    model_id: str
    version: int
    margin: float
    unit: str
    name: str
    weight: float
    status: RollingGuardrailBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingGuardrailBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingGuardrailBudgetStatus) -> bool:
        match self.status:
            case RollingGuardrailBudgetStatus.CREATED:
                return next_ == RollingGuardrailBudgetStatus.VALIDATED or next_ == RollingGuardrailBudgetStatus.RETIRED
            case RollingGuardrailBudgetStatus.VALIDATED:
                return next_ == RollingGuardrailBudgetStatus.PUBLISHED or next_ == RollingGuardrailBudgetStatus.RETIRED
            case RollingGuardrailBudgetStatus.PUBLISHED:
                return next_ == RollingGuardrailBudgetStatus.RETIRED
        return False

    def move_to(self, next_: RollingGuardrailBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling guardrail budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(self.margin - float(self.version), 2)

    def copy(self) -> RollingGuardrailBudget:
        return RollingGuardrailBudget(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            version=self.version,
            margin=self.margin,
            unit=self.unit,
            name=self.name,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rolling_guardrail_budget(code: str, label: str) -> RollingGuardrailBudget:
    """Starts a rolling guardrail budget in status created."""
    return RollingGuardrailBudget(
        code=code,
        label=label,
        model_id="",
        version=0,
        margin=0.0,
        unit="",
        name="",
        weight=0.0,
        status=RollingGuardrailBudgetStatus.CREATED,
    )


class RollingGuardrailBudgetRule(Protocol):
    """A rule a rolling guardrail budget must pass. Check returns its problems, or none."""

    def check(self, item: RollingGuardrailBudget) -> list[str]: ...


@dataclass
class RollingGuardrailBudgetLabelLengthRule:
    max_length: int

    def check(self, item: RollingGuardrailBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingGuardrailBudgetRequiredCodeRule:
    message: str

    def check(self, item: RollingGuardrailBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingGuardrailBudgetCodePrefixRule:
    prefix: str

    def check(self, item: RollingGuardrailBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingGuardrailBudgetVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingGuardrailBudget) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class RollingGuardrailBudgetWeightRangeRule:
    min: float
    max: float

    def check(self, item: RollingGuardrailBudget) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class RollingGuardrailBudgetValidator:
    """Runs every rule of a rolling guardrail budget."""

    rules: list[RollingGuardrailBudgetRule]

    def validate(self, item: RollingGuardrailBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingGuardrailBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingGuardrailBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_guardrail_budget_validator() -> RollingGuardrailBudgetValidator:
    return RollingGuardrailBudgetValidator(
        rules=[RollingGuardrailBudgetLabelLengthRule(max_length=80), RollingGuardrailBudgetRequiredCodeRule(message="rolling guardrail budget needs a value"), RollingGuardrailBudgetCodePrefixRule(prefix="ACM"), RollingGuardrailBudgetVersionRangeRule(min=16, max=86400), RollingGuardrailBudgetWeightRangeRule(min=9.4, max=2000.4)],
    )


class RollingGuardrailBudgetStore(Protocol):
    """Keeps rolling guardrail budgets by code."""

    def find(self, code: str) -> RollingGuardrailBudget | None: ...

    def save(self, item: RollingGuardrailBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingGuardrailBudget]: ...


@dataclass
class MemoryRollingGuardrailBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingGuardrailBudget]
    order: list[str]

    def find(self, code: str) -> RollingGuardrailBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingGuardrailBudget) -> None:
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

    def list(self) -> list[RollingGuardrailBudget]:
        out: list[RollingGuardrailBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_guardrail_budget_store() -> RollingGuardrailBudgetStore:
    return MemoryRollingGuardrailBudgetStore(items={}, order=[])


@dataclass
class CachedRollingGuardrailBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingGuardrailBudgetStore
    entries: dict[str, RollingGuardrailBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingGuardrailBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingGuardrailBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingGuardrailBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingGuardrailBudget]:
        return self.inner.list()


def new_cached_rolling_guardrail_budget_store(
    inner: MemoryRollingGuardrailBudgetStore,
    ttl: int,
    clock: Clock,
) -> RollingGuardrailBudgetStore:
    return CachedRollingGuardrailBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingGuardrailBudgetQuery:
    """Selects rolling guardrail budgets. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingGuardrailBudget) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingGuardrailBudget]) -> list[RollingGuardrailBudget]:
        matched: list[RollingGuardrailBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_guardrail_budgets(
    store: RollingGuardrailBudgetStore,
    query: RollingGuardrailBudgetQuery,
) -> list[RollingGuardrailBudget]:
    return query.apply(store.list())


@dataclass
class RollingGuardrailBudgetView:
    """How screens and exports show a rolling guardrail budget."""

    code_text: str
    label_text: str
    model_id: str
    version: str
    margin: str
    unit: str
    name: str
    weight_text: str
    status_label: str


def to_rolling_guardrail_budget_view(item: RollingGuardrailBudget) -> RollingGuardrailBudgetView:
    return RollingGuardrailBudgetView(
        code_text=truncate(item.code, 64),
        label_text=item.label,
        model_id=item.model_id,
        version=str(item.version),
        margin=format(item.margin, ".2f"),
        unit=truncate(item.unit, 80),
        name=item.name,
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_guardrail_budget_views(items: list[RollingGuardrailBudget]) -> list[RollingGuardrailBudgetView]:
    views: list[RollingGuardrailBudgetView] = []
    for item in items:
        views.append(to_rolling_guardrail_budget_view(item))
    return views


def sum_rolling_guardrail_budget_view(view: RollingGuardrailBudgetView) -> float:
    parsed_version = int(view.version)
    parsed_margin = float(view.margin)
    parsed_weight = float(view.weight_text)
    return float(parsed_version) + parsed_margin + parsed_weight


@dataclass
class RollingGuardrailBudgetReport:
    """Totals of rolling guardrail budgets by unit."""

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


def build_rolling_guardrail_budget_report(
    title: str,
    items: list[RollingGuardrailBudget],
    clock: Clock,
) -> RollingGuardrailBudgetReport:
    groups: dict[str, list[RollingGuardrailBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingGuardrailBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return RollingGuardrailBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingGuardrailBudgetDesk:
    """Moves rolling guardrail budgets through their life cycle and keeps a journal of what it did."""

    store: RollingGuardrailBudgetStore
    validator: RollingGuardrailBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingGuardrailBudgetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling guardrail budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingGuardrailBudgetStatus.RETIRED)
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


def new_rolling_guardrail_budget_desk(
    store: RollingGuardrailBudgetStore,
    clock: Clock,
) -> RollingGuardrailBudgetDesk:
    return RollingGuardrailBudgetDesk(
        store=store,
        validator=default_rolling_guardrail_budget_validator(),
        clock=clock,
        journal=[],
    )


def merge_rolling_guardrail_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_guardrail_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-guardrail-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_guardrail_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88298.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88298.0:
            break
        spent += amount
        accepted += 1
    return accepted
