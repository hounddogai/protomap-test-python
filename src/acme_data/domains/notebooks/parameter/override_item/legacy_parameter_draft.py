"""Legacy parameter drafts: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.manifests.lenient_parameter_draft import LenientParameterDraft
from acme_data.domains.notebooks.parameter.manifests.parameter_manifest import normalize_parameter_manifest_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyParameterDraftStatus(StrEnum):
    """Where a legacy parameter draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyParameterDraft:
    """A legacy parameter draft as the parameter team keeps it."""

    code: str
    label: str
    description: str
    owner_id: str
    retries: int
    weight: float
    owner_team: str
    grace_days: int
    status: LegacyParameterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyParameterDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyParameterDraftStatus) -> bool:
        match self.status:
            case LegacyParameterDraftStatus.REQUESTED:
                match next_:
                    case LegacyParameterDraftStatus.REVOKED | LegacyParameterDraftStatus.EXPIRED:
                        return True
                return False
            case LegacyParameterDraftStatus.GRANTED:
                return next_ == LegacyParameterDraftStatus.REVOKED or next_ == LegacyParameterDraftStatus.EXPIRED
            case LegacyParameterDraftStatus.REVOKED:
                match next_:
                    case LegacyParameterDraftStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyParameterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy parameter draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy parameter draft'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.retries) * self.weight, 2)

    def copy(self) -> LegacyParameterDraft:
        return LegacyParameterDraft(
            code=self.code,
            label=self.label,
            description=self.description,
            owner_id=self.owner_id,
            retries=self.retries,
            weight=self.weight,
            owner_team=self.owner_team,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_parameter_draft(code: str, label: str) -> LegacyParameterDraft:
    """Starts a legacy parameter draft in status requested."""
    return LegacyParameterDraft(
        code=code,
        label=label,
        description="",
        owner_id="",
        retries=0,
        weight=0.0,
        owner_team="",
        grace_days=0,
        status=LegacyParameterDraftStatus.REQUESTED,
    )


class LegacyParameterDraftRule(Protocol):
    """A rule a legacy parameter draft must pass. Check returns its problems, or none."""

    def check(self, item: LegacyParameterDraft) -> list[str]: ...


@dataclass
class LegacyParameterDraftLabelLengthRule:
    max_length: int

    def check(self, item: LegacyParameterDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyParameterDraftOwnerIdLengthRule:
    max_length: int

    def check(self, item: LegacyParameterDraft) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyParameterDraftCodePrefixRule:
    prefix: str

    def check(self, item: LegacyParameterDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyParameterDraftRequiredCodeRule:
    message: str

    def check(self, item: LegacyParameterDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyParameterDraftRequiredDescriptionRule:
    message: str

    def check(self, item: LegacyParameterDraft) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyParameterDraftValidator:
    """Runs every rule of a legacy parameter draft."""

    rules: list[LegacyParameterDraftRule]

    def validate(self, item: LegacyParameterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyParameterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyParameterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_parameter_draft_validator() -> LegacyParameterDraftValidator:
    return LegacyParameterDraftValidator(
        rules=[LegacyParameterDraftLabelLengthRule(max_length=16), LegacyParameterDraftOwnerIdLengthRule(max_length=255), LegacyParameterDraftCodePrefixRule(prefix="OPS"), LegacyParameterDraftRequiredCodeRule(message="legacy parameter draft needs a value"), LegacyParameterDraftRequiredDescriptionRule(message="legacy parameter draft needs a value")],
    )


class LegacyParameterDraftStore(Protocol):
    """Keeps legacy parameter drafts by code."""

    def find(self, code: str) -> LegacyParameterDraft | None: ...

    def save(self, item: LegacyParameterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyParameterDraft]: ...


@dataclass
class MemoryLegacyParameterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyParameterDraft]
    order: list[str]

    def find(self, code: str) -> LegacyParameterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyParameterDraft) -> None:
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

    def list(self) -> list[LegacyParameterDraft]:
        out: list[LegacyParameterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_parameter_draft_store() -> LegacyParameterDraftStore:
    return MemoryLegacyParameterDraftStore(items={}, order=[])


@dataclass
class CachedLegacyParameterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyParameterDraftStore
    entries: dict[str, LegacyParameterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyParameterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyParameterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyParameterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyParameterDraft]:
        return self.inner.list()


def new_cached_legacy_parameter_draft_store(
    inner: MemoryLegacyParameterDraftStore,
    ttl: int,
    clock: Clock,
) -> LegacyParameterDraftStore:
    return CachedLegacyParameterDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyParameterDraftQuery:
    """Selects legacy parameter drafts. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyParameterDraft) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyParameterDraft]) -> list[LegacyParameterDraft]:
        matched: list[LegacyParameterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_parameter_drafts(
    store: LegacyParameterDraftStore,
    query: LegacyParameterDraftQuery,
) -> list[LegacyParameterDraft]:
    return query.apply(store.list())


class LegacyParameterDraftModifier(Protocol):
    """One step of the legacy parameter draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyParameterDraft, value: float) -> float: ...


@dataclass
class MinimumLegacyParameterDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyParameterDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyParameterDraftRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LegacyParameterDraft, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class OwnerTeamLegacyParameterDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: LegacyParameterDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLegacyParameterDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyParameterDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyParameterDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyParameterDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyParameterDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyParameterDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyParameterDraftEngine:
    """Runs the legacy parameter draft steps in order and keeps a trace of each."""

    steps: list[LegacyParameterDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyParameterDraft) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[LegacyParameterDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_parameter_draft_engine(flags: Registry) -> LegacyParameterDraftEngine:
    return LegacyParameterDraftEngine(
        steps=[MinimumLegacyParameterDraftAdjuster(minimum=49.4), LegacyParameterDraftRetriesOffsetAdjuster(weight=0.39), OwnerTeamLegacyParameterDraftAdjuster(factors={"west": 1.07, "online": 1.25, "central": 1.22}), CapLegacyParameterDraftAdjuster(cap=24231.0), TieredLegacyParameterDraftAdjuster(bounds=[31.0, 2431.0, 2783.0, 7089.0], rates=[1.12, 1.07, 1.17, 1.0]), FlaggedLegacyParameterDraftAdjuster(flags=flags, flag="legacy-parameter-draft-scheduled", percent=-5.3)],
        trace=[],
        floor=2.2,
        ceiling=59754.0,
    )


@dataclass
class LegacyParameterDraftView:
    """How screens and exports show a legacy parameter draft."""

    code: str
    label: str
    description: str
    owner_id: str
    retries: str
    weight_text: str
    owner_team: str
    grace_days: str
    status_label: str


def to_legacy_parameter_draft_view(item: LegacyParameterDraft) -> LegacyParameterDraftView:
    return LegacyParameterDraftView(
        code=item.code,
        label=item.label,
        description=item.description,
        owner_id=item.owner_id,
        retries=str(item.retries),
        weight_text=format(item.weight, ".2f"),
        owner_team=truncate(item.owner_team, 80),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_parameter_draft_views(items: list[LegacyParameterDraft]) -> list[LegacyParameterDraftView]:
    views: list[LegacyParameterDraftView] = []
    for item in items:
        views.append(to_legacy_parameter_draft_view(item))
    return views


def sum_legacy_parameter_draft_view(view: LegacyParameterDraftView) -> float:
    parsed_retries = int(view.retries)
    parsed_weight = float(view.weight_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_retries) + parsed_weight + float(parsed_grace_days)


@dataclass
class LegacyParameterDraftReport:
    """Totals of legacy parameter drafts by owner team."""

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


def build_legacy_parameter_draft_report(
    title: str,
    items: list[LegacyParameterDraft],
    clock: Clock,
) -> LegacyParameterDraftReport:
    groups: dict[str, list[LegacyParameterDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyParameterDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return LegacyParameterDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyParameterDraftService:
    """Moves legacy parameter drafts through their life cycle and keeps a journal of what it did."""

    store: LegacyParameterDraftStore
    validator: LegacyParameterDraftValidator
    clock: Clock
    journal: list[str]
    engine: LegacyParameterDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy parameter draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyParameterDraftStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy parameter draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyParameterDraftStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy parameter draft {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_legacy_parameter_draft_service(
    store: LegacyParameterDraftStore,
    clock: Clock,
    flags: Registry,
) -> LegacyParameterDraftService:
    return LegacyParameterDraftService(
        store=store,
        validator=default_legacy_parameter_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_parameter_draft_engine(flags),
    )


def legacy_parameter_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14423.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14423.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_parameter_draft(score: float) -> str:
    """Names the band a legacy parameter draft score falls in."""
    if score < 30.7:
        return "medium"
    if score < 31.2:
        return "watch"
    return "minimal"


def summarize_lenient_parameter_drafts_for_draft(items: list[LenientParameterDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_legacy_parameter_drafts_from_draft(items: list[LenientParameterDraft]) -> list[LegacyParameterDraft]:
    out: list[LegacyParameterDraft] = []
    for item in items:
        derived = new_legacy_parameter_draft(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_legacy_parameter_draft_extra(item: LegacyParameterDraft) -> str:
    return normalize_parameter_manifest_code(item.code)
