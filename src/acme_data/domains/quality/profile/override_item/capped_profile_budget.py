"""Capped profile budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedProfileBudgetStatus(StrEnum):
    """Where a capped profile budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedProfileBudget:
    """One capped profile budget, with what the planners need to act on it."""

    code: str
    title: str
    maximum: float
    notes: str
    locale: str
    pinned: bool
    grace_days: int
    external_ref: str
    status: CappedProfileBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedProfileBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedProfileBudgetStatus) -> bool:
        match self.status:
            case CappedProfileBudgetStatus.PROPOSED:
                match next_:
                    case CappedProfileBudgetStatus.REJECTED:
                        return True
                return False
            case CappedProfileBudgetStatus.APPROVED:
                match next_:
                    case CappedProfileBudgetStatus.REJECTED | CappedProfileBudgetStatus.WITHDRAWN:
                        return True
                return False
            case CappedProfileBudgetStatus.REJECTED:
                return next_ == CappedProfileBudgetStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedProfileBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped profile budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(self.maximum + float(self.grace_days), 2)

    def copy(self) -> CappedProfileBudget:
        return CappedProfileBudget(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            notes=self.notes,
            locale=self.locale,
            pinned=self.pinned,
            grace_days=self.grace_days,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_profile_budget(code: str, title: str) -> CappedProfileBudget:
    """Starts a capped profile budget in status proposed."""
    return CappedProfileBudget(
        code=code,
        title=title,
        maximum=0.0,
        notes="",
        locale="",
        pinned=False,
        grace_days=0,
        external_ref="",
        status=CappedProfileBudgetStatus.PROPOSED,
    )


class CappedProfileBudgetRule(Protocol):
    """A rule a capped profile budget must pass. Check returns its problems, or none."""

    def check(self, item: CappedProfileBudget) -> list[str]: ...


@dataclass
class CappedProfileBudgetCodePrefixRule:
    prefix: str

    def check(self, item: CappedProfileBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedProfileBudgetRequiredCodeRule:
    message: str

    def check(self, item: CappedProfileBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedProfileBudgetRequiredTitleRule:
    message: str

    def check(self, item: CappedProfileBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedProfileBudgetValidator:
    """Runs every rule of a capped profile budget."""

    rules: list[CappedProfileBudgetRule]

    def validate(self, item: CappedProfileBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedProfileBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedProfileBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_profile_budget_validator() -> CappedProfileBudgetValidator:
    return CappedProfileBudgetValidator(
        rules=[CappedProfileBudgetCodePrefixRule(prefix="REF"), CappedProfileBudgetRequiredCodeRule(message="capped profile budget needs this field"), CappedProfileBudgetRequiredTitleRule(message="capped profile budget needs a value")],
    )


class CappedProfileBudgetStore(Protocol):
    """Keeps capped profile budgets by code."""

    def find(self, code: str) -> CappedProfileBudget | None: ...

    def save(self, item: CappedProfileBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedProfileBudget]: ...


@dataclass
class MemoryCappedProfileBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedProfileBudget]
    order: list[str]

    def find(self, code: str) -> CappedProfileBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedProfileBudget) -> None:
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

    def list(self) -> list[CappedProfileBudget]:
        out: list[CappedProfileBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_profile_budget_store() -> CappedProfileBudgetStore:
    return MemoryCappedProfileBudgetStore(items={}, order=[])


@dataclass
class CachedCappedProfileBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedProfileBudgetStore
    entries: dict[str, CappedProfileBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedProfileBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedProfileBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedProfileBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedProfileBudget]:
        return self.inner.list()


def new_cached_capped_profile_budget_store(
    inner: MemoryCappedProfileBudgetStore,
    ttl: int,
    clock: Clock,
) -> CappedProfileBudgetStore:
    return CachedCappedProfileBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedProfileBudgetQuery:
    """Selects capped profile budgets. Empty fields match all."""

    locale: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedProfileBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedProfileBudget]) -> list[CappedProfileBudget]:
        matched: list[CappedProfileBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_profile_budgets(
    store: CappedProfileBudgetStore,
    query: CappedProfileBudgetQuery,
) -> list[CappedProfileBudget]:
    return query.apply(store.list())


class CappedProfileBudgetStep(Protocol):
    """One step of the capped profile budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedProfileBudget, value: float) -> float: ...


@dataclass
class FlaggedCappedProfileBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedProfileBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedProfileBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedProfileBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedProfileBudgetMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: CappedProfileBudget, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class PercentCappedProfileBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedProfileBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleCappedProfileBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedProfileBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedProfileBudgetEngine:
    """Runs the capped profile budget steps in order and keeps a trace of each."""

    steps: list[CappedProfileBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedProfileBudget) -> float:
        current = item.net_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedProfileBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_profile_budget_engine(flags: Registry) -> CappedProfileBudgetEngine:
    return CappedProfileBudgetEngine(
        steps=[FlaggedCappedProfileBudgetAdjuster(flags=flags, flag="capped-profile-budget-global", percent=7.4), RoundingCappedProfileBudgetAdjuster(step=5.0), CappedProfileBudgetMaximumOffsetAdjuster(weight=1.0), PercentCappedProfileBudgetAdjuster(percent=-21.6), LocaleCappedProfileBudgetAdjuster(factors={"north": 0.74, "east": 0.74})],
        trace=[],
        floor=4.0,
        ceiling=14712.6,
    )


@dataclass
class CappedProfileBudgetView:
    """How screens and exports show a capped profile budget."""

    code: str
    title_text: str
    maximum: str
    notes_text: str
    locale: str
    pinned: str
    grace_days: str
    external_ref_text: str
    status_label: str


def to_capped_profile_budget_view(item: CappedProfileBudget) -> CappedProfileBudgetView:
    return CappedProfileBudgetView(
        code=item.code,
        title_text=item.title,
        maximum=format(item.maximum, ".2f"),
        notes_text=item.notes,
        locale=item.locale,
        pinned=f"{item.pinned}",
        grace_days=str(item.grace_days),
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_capped_profile_budget_views(items: list[CappedProfileBudget]) -> list[CappedProfileBudgetView]:
    views: list[CappedProfileBudgetView] = []
    for item in items:
        views.append(to_capped_profile_budget_view(item))
    return views


def sum_capped_profile_budget_view(view: CappedProfileBudgetView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_grace_days = int(view.grace_days)
    return parsed_maximum + float(parsed_grace_days)


@dataclass
class CappedProfileBudgetReport:
    """Totals of capped profile budgets by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_capped_profile_budget_report(
    title: str,
    items: list[CappedProfileBudget],
    clock: Clock,
) -> CappedProfileBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CappedProfileBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedProfileBudgetCoordinator:
    """Moves capped profile budgets through their life cycle and keeps a journal of what it did."""

    store: CappedProfileBudgetStore
    validator: CappedProfileBudgetValidator
    clock: Clock
    journal: list[str]
    engine: CappedProfileBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped profile budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedProfileBudgetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped profile budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedProfileBudgetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped profile budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_capped_profile_budget_coordinator(
    store: CappedProfileBudgetStore,
    clock: Clock,
    flags: Registry,
) -> CappedProfileBudgetCoordinator:
    return CappedProfileBudgetCoordinator(
        store=store,
        validator=default_capped_profile_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_profile_budget_engine(flags),
    )


def probe_capped_profile_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-profile-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_profile_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_capped_profile_budget(score: float) -> str:
    """Names the band a capped profile budget score falls in."""
    if score < 49.9:
        return "watch"
    if score < 52.1:
        return "medium"
    if score < 61.1:
        return "low"
    if score < 90.1:
        return "ok"
    return "critical"
