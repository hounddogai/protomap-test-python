"""Capped tag policy drafts: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedTagPolicyDraftStatus(StrEnum):
    """Where a capped tag policy draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedTagPolicyDraft:
    """The record of a capped tag policy draft and its current status."""

    code: str
    name: str
    grace_days: int
    title: str
    attempts: int
    drift: float
    budget: float
    notes: str
    status: CappedTagPolicyDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTagPolicyDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedTagPolicyDraftStatus) -> bool:
        match self.status:
            case CappedTagPolicyDraftStatus.PLANNED:
                match next_:
                    case CappedTagPolicyDraftStatus.COMPLETED:
                        return True
                return False
            case CappedTagPolicyDraftStatus.SCHEDULED:
                return next_ == CappedTagPolicyDraftStatus.COMPLETED
            case CappedTagPolicyDraftStatus.IN_PROGRESS:
                match next_:
                    case CappedTagPolicyDraftStatus.COMPLETED | CappedTagPolicyDraftStatus.CANCELLED:
                        return True
                return False
            case CappedTagPolicyDraftStatus.COMPLETED:
                return next_ == CappedTagPolicyDraftStatus.CANCELLED
        return False

    def move_to(self, next_: CappedTagPolicyDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped tag policy draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.drift + float(self.grace_days), 2)

    def copy(self) -> CappedTagPolicyDraft:
        return CappedTagPolicyDraft(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            title=self.title,
            attempts=self.attempts,
            drift=self.drift,
            budget=self.budget,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_tag_policy_draft(code: str, name: str) -> CappedTagPolicyDraft:
    """Starts a capped tag policy draft in status planned."""
    return CappedTagPolicyDraft(
        code=code,
        name=name,
        grace_days=0,
        title="",
        attempts=0,
        drift=0.0,
        budget=0.0,
        notes="",
        status=CappedTagPolicyDraftStatus.PLANNED,
    )


class CappedTagPolicyDraftRule(Protocol):
    """A rule a capped tag policy draft must pass. Check returns its problems, or none."""

    def check(self, item: CappedTagPolicyDraft) -> list[str]: ...


@dataclass
class CappedTagPolicyDraftDriftRangeRule:
    min: float
    max: float

    def check(self, item: CappedTagPolicyDraft) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedTagPolicyDraftAllowedNotesRule:
    allowed: list[str]

    def check(self, item: CappedTagPolicyDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is not allowed"]
        return []


@dataclass
class CappedTagPolicyDraftBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CappedTagPolicyDraft) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedTagPolicyDraftRequiredNotesRule:
    message: str

    def check(self, item: CappedTagPolicyDraft) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTagPolicyDraftValidator:
    """Runs every rule of a capped tag policy draft."""

    rules: list[CappedTagPolicyDraftRule]

    def validate(self, item: CappedTagPolicyDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedTagPolicyDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedTagPolicyDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_tag_policy_draft_validator() -> CappedTagPolicyDraftValidator:
    return CappedTagPolicyDraftValidator(
        rules=[CappedTagPolicyDraftDriftRangeRule(min=6.3, max=1649.7), CappedTagPolicyDraftAllowedNotesRule(allowed=[]), CappedTagPolicyDraftBudgetRangeRule(min=9.3, max=3510.3), CappedTagPolicyDraftRequiredNotesRule(message="capped tag policy draft needs an entry")],
    )


class CappedTagPolicyDraftStore(Protocol):
    """Keeps capped tag policy drafts by code."""

    def find(self, code: str) -> CappedTagPolicyDraft | None: ...

    def save(self, item: CappedTagPolicyDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedTagPolicyDraft]: ...


@dataclass
class MemoryCappedTagPolicyDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedTagPolicyDraft]
    order: list[str]

    def find(self, code: str) -> CappedTagPolicyDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedTagPolicyDraft) -> None:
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

    def list(self) -> list[CappedTagPolicyDraft]:
        out: list[CappedTagPolicyDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_tag_policy_draft_store() -> CappedTagPolicyDraftStore:
    return MemoryCappedTagPolicyDraftStore(items={}, order=[])


@dataclass
class CachedCappedTagPolicyDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedTagPolicyDraftStore
    entries: dict[str, CappedTagPolicyDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedTagPolicyDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedTagPolicyDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedTagPolicyDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedTagPolicyDraft]:
        return self.inner.list()


def new_cached_capped_tag_policy_draft_store(
    inner: MemoryCappedTagPolicyDraftStore,
    ttl: int,
    clock: Clock,
) -> CappedTagPolicyDraftStore:
    return CachedCappedTagPolicyDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedTagPolicyDraftQuery:
    """Selects capped tag policy drafts. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedTagPolicyDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedTagPolicyDraft]) -> list[CappedTagPolicyDraft]:
        matched: list[CappedTagPolicyDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_tag_policy_drafts(
    store: CappedTagPolicyDraftStore,
    query: CappedTagPolicyDraftQuery,
) -> list[CappedTagPolicyDraft]:
    return query.apply(store.list())


class CappedTagPolicyDraftStep(Protocol):
    """One step of the capped tag policy draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedTagPolicyDraft, value: float) -> float: ...


@dataclass
class NameCappedTagPolicyDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedTagPolicyDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCappedTagPolicyDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedTagPolicyDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCappedTagPolicyDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedTagPolicyDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedTagPolicyDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedTagPolicyDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCappedTagPolicyDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedTagPolicyDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedTagPolicyDraftEngine:
    """Runs the capped tag policy draft steps in order and keeps a trace of each."""

    steps: list[CappedTagPolicyDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedTagPolicyDraft) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedTagPolicyDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_tag_policy_draft_engine(flags: Registry) -> CappedTagPolicyDraftEngine:
    return CappedTagPolicyDraftEngine(
        steps=[NameCappedTagPolicyDraftAdjuster(factors={"online": 0.8}), RoundingCappedTagPolicyDraftAdjuster(step=5.0), MinimumCappedTagPolicyDraftAdjuster(minimum=49.9), TieredCappedTagPolicyDraftAdjuster(bounds=[3456.0, 5360.0, 6521.0, 6895.0], rates=[0.88, 1.0, 0.85, 1.11]), FlaggedCappedTagPolicyDraftAdjuster(flags=flags, flag="capped-tag-policy-draft-lenient", percent=9.4)],
        trace=[],
        floor=4.5,
        ceiling=1058.2,
    )


@dataclass
class CappedTagPolicyDraftView:
    """How screens and exports show a capped tag policy draft."""

    code: str
    name_text: str
    grace_days: str
    title_text: str
    attempts: str
    drift_text: str
    budget_text: str
    notes: str
    status_label: str


def to_capped_tag_policy_draft_view(item: CappedTagPolicyDraft) -> CappedTagPolicyDraftView:
    return CappedTagPolicyDraftView(
        code=item.code,
        name_text=item.name,
        grace_days=str(item.grace_days),
        title_text=item.title,
        attempts=str(item.attempts),
        drift_text=format(item.drift, ".2f"),
        budget_text=format(item.budget, ".2f"),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_capped_tag_policy_draft_views(items: list[CappedTagPolicyDraft]) -> list[CappedTagPolicyDraftView]:
    views: list[CappedTagPolicyDraftView] = []
    for item in items:
        views.append(to_capped_tag_policy_draft_view(item))
    return views


def sum_capped_tag_policy_draft_view(view: CappedTagPolicyDraftView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_attempts = int(view.attempts)
    parsed_drift = float(view.drift_text)
    return float(parsed_grace_days) + float(parsed_attempts) + parsed_drift


@dataclass
class CappedTagPolicyDraftReport:
    """Totals of capped tag policy drafts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_tag_policy_draft_report(
    title: str,
    items: list[CappedTagPolicyDraft],
    clock: Clock,
) -> CappedTagPolicyDraftReport:
    groups: dict[str, list[CappedTagPolicyDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedTagPolicyDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return CappedTagPolicyDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedTagPolicyDraftManager:
    """Moves capped tag policy drafts through their life cycle and keeps a journal of what it did."""

    store: CappedTagPolicyDraftStore
    validator: CappedTagPolicyDraftValidator
    clock: Clock
    journal: list[str]
    engine: CappedTagPolicyDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped tag policy draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedTagPolicyDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped tag policy draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedTagPolicyDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped tag policy draft {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_capped_tag_policy_draft_manager(
    store: CappedTagPolicyDraftStore,
    clock: Clock,
    flags: Registry,
) -> CappedTagPolicyDraftManager:
    return CappedTagPolicyDraftManager(
        store=store,
        validator=default_capped_tag_policy_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_tag_policy_draft_engine(flags),
    )


def capped_tag_policy_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21853.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21853.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_tag_policy_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_tag_policy_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_capped_tag_policy_draft_code(code: str) -> str:
    """Puts a capped tag policy draft code in its canonical CTPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CTPD-"):
        return clean
    return f"CTPD-{clean.replace(' ', '-')}"
