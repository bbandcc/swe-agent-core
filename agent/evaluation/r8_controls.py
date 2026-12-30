"""Local admission and exclusive main16 slot accounting. No HTTP or credential mutation."""
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from types import MappingProxyType

from pydantic import SecretStr

from agent.config import ModelSettings
from agent.evaluation.benchmark_budget_resume import BatchJournalLock
from agent.evaluation.native_nontls_profile import (
    ASTROPY6938, ASTROPY14995, DJANGO13768, DJANGO15252, FLASK5063, MATPLOTLIB23913,
    MATPLOTLIB25079, PYLINT7228, SKLEARN13142, SKLEARN13496, SPHINX7975, SPHINX8435,
    SYMPY14308, SYMPY18835, XARRAY4094, XARRAY4493,
)
from agent.evaluation.pilot_spend import (
    FLASH_WIRE_IDS, INPUT_TOKENS, OUTPUT_TOKENS, RESERVE_MICROCNY, reservation_microcny,
)
from agent.evaluation.trial_spend import TRIAL_LIMIT_MICROCNY
from agent.runtime import AgentCodeRevision, RunConfig
from agent.runtime.architect_variant import ArchitectVariant
from agent.runtime.revision import detect_agent_code_revision
from agent.verification import RepairPolicy

ROOT = Path(__file__).resolve().parents[2]
MODEL = "deepseek-v4-flash"
PRICE_SOURCE = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
TARGET = "https://github.com/bbandcc/swe-agent-core"
VARIANTS = MappingProxyType({
    "C7": ArchitectVariant.CHECK,
    "C8": ArchitectVariant.PLAN,
    "C9": ArchitectVariant.EVIDENCE,
    "C10": ArchitectVariant.EXTRACTION,
})
ARMS = ("C0", "C1", "C2", "C3", "C4", "C5", "C6", *VARIANTS, "C11")
# Frozen R8 panel, SWE-bench dataset revision 6ec7bb89b9342f664a54a6e0a6ea6501d3437cc2.
PANEL = (
    (SPHINX8435, "5d8d6275a54f2c5fb72b82383b5712c22d337634"),
    (SKLEARN13142, "1c8668b0a021832386470ddf740d834e02c66f69"),
    (PYLINT7228, "d597f252915ddcaaa15ccdfcb35670152cb83587"),
    (ASTROPY14995, "b16c7d12ccbc7b2d20364b89fb44285bcbfede54"),
)

BATCHES = MappingProxyType({
    "B1": PANEL,
    "B2": (
        (ASTROPY6938, "c76af9ed6bb89bfba45b9f5bc1e635188278e2fa"),
        (SPHINX7975, "4ec6cbe341fd84468c448e20082c778043bbea4b"),
        (MATPLOTLIB23913, "5c4595267ccd3daf78f5fd05693b7ecbcd575c1e"),
        (MATPLOTLIB25079, "66f7956984cbfc3647e867c6e5fde889a89c64ef"),
    ),
    "B3": (
        (XARRAY4094, "a64cf2d5476e7bbda099b34c40b7be1880dbd39a"),
        (DJANGO15252, "361bb8f786f112ee275be136795c0b1ecefff928"),
        (SKLEARN13496, "3aefc834dce72e850bff48689bea3c7dff5f3fad"),
        (SYMPY18835, "516fa83e69caf1e68306cfc912a13f36c434d51c"),
    ),
    "B4": (
        (DJANGO13768, "965d2d95c630939b53eb60d9c169f5dfc77ee0c6"),
        (FLASK5063, "182ce3dd15dfa3537391c3efaf9c3ff407d134d4"),
        (SYMPY14308, "fb536869fb7aa28b2695ad7a3b70949926b291c4"),
        (XARRAY4493, "a5f53e203c52a7605d5db799864046471115d04f"),
    ),
})


def start_reserve(arm: str) -> int:
    if arm in VARIANTS:
        return reservation_microcny(INPUT_TOKENS, VARIANTS[arm].plan_limit)
    return reservation_microcny(INPUT_TOKENS, 4096 if arm == "C6" else OUTPUT_TOKENS)


def arm_config(base: RunConfig, arm: str) -> RunConfig:
    """Apply one independent experiment to the supplied baseline."""
    if arm not in ARMS:
        raise ValueError("unknown arm")
    thinking = arm == "C6" or arm in VARIANTS
    return replace(
        base, thinking_mode="enabled" if thinking else "disabled",
        architect_variant=VARIANTS.get(arm),
        model_max_output_tokens=4096 if thinking else 2048 if arm == "C11" else base.model_max_output_tokens,
        last_n_observations=4 if arm == "C1" else None,
        research_round_limit={"C2": 3, "C11": 2}.get(arm),
        compact_exchanges=arm == "C11",
        format_retry_limit=1 if arm == "C5" else 0,
        local_retry_limit=2 if arm == "C3" else 0,
        repair_policy=(RepairPolicy.BOUNDED_F2P_FEEDBACK if arm == "C4"
                       else RepairPolicy.REGRESSION_ONLY),
    )


def _legacy(path):
    return "native-unhinted20-four-cny-v1" in [
        part.rstrip(" .").casefold() for part in str(path).replace("\\", "/").split("/")
    ]


@dataclass(frozen=True)
class Approval:
    directory: Path
    revision: AgentCodeRevision
    model: ModelSettings
    budget: int
    price_sha256: str
    receipt_sha256: str
    arm: str
    global_budget: int | None = None
    ledger_dir: Path | None = None


def _overlaps(left, right):
    return left.is_relative_to(right) or right.is_relative_to(left)


def _device_path(path):
    spelling = str(path).replace("\\", "/") + "/"
    return "//?/" in spelling or "//./" in spelling


def _outside(path):
    if (not isinstance(path, Path) or _device_path(path) or not path.is_absolute()
            or _overlaps(path, ROOT) or _legacy(path)
            or any(part.endswith((".", " ")) for part in path.parts)):
        return False
    try:
        if (not path.parent.is_dir()
                or any(p.is_symlink() or p.is_junction() for p in (path, *path.parents))):
            return False
        resolved = path.resolve()
        if resolved != path or _device_path(resolved) or _overlaps(resolved, ROOT) or _legacy(resolved):
            return False
        # The leaf may be new, but every parent must be outside the repository by identity.
        existing = (path, *path.parents) if path.exists() else path.parents
        return not any(ancestor.samefile(ROOT) for ancestor in existing)
    except (OSError, RuntimeError, ValueError):
        return False


def _regular(path):
    if not path or _device_path(path) or _legacy(path) or ".." in path.parts or _legacy(path.resolve()):
        raise ValueError
    if any(p.is_symlink() or p.is_junction() for p in (path, *path.parents)):
        raise ValueError
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
        raise ValueError
    return path.read_bytes()


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)


def _snapshot(path):
    raw = _regular(path)
    data = json.loads(raw, object_pairs_hook=_unique, parse_float=Decimal)
    if type(data) is not dict:
        raise ValueError
    return data, sha256(raw).hexdigest()


def _price(path, budget):
    data, digest = _snapshot(path)
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    if (data.get("date") != today or data.get("source") != PRICE_SOURCE
            or data.get("currency") != "CNY" or data.get("model") != MODEL):
        raise ValueError
    for key, value in (("cache_hit", "0.04"), ("cache_miss", "2"), ("output", "8")):
        if Decimal(str(data[key])) != Decimal(value):
            raise ValueError
    balance = Decimal(str(data["balance_cny"]))
    if (MODEL not in FLASH_WIRE_IDS or not balance.is_finite() or balance < budget
            or INPUT_TOKENS * 2 + OUTPUT_TOKENS * 8 != RESERVE_MICROCNY):
        raise ValueError
    return digest


def _ci(path, revision):
    data, digest = _snapshot(path)
    required = dict(kind="EXACT_PUBLIC_PUSH_AND_CI_RECEIPT", private_source_sha=revision.commit_sha,
                    target=TARGET, ci_status="completed", ci_conclusion="success",
                    ubuntu_conclusion="success", windows_conclusion="success")
    if (not revision.commit_sha or any(data.get(k) != v for k, v in required.items())
            or not re.fullmatch("[a-f0-9]{40}", data["public_commit_sha"])
            or type(data["ci_run_id"]) is not int or data["ci_run_id"] <= 51007684212):
        raise ValueError
    return digest


def _model(path):
    lines = _regular(path).decode("utf-8-sig").splitlines()
    keys = [line.strip().partition("=")[2].strip() for line in lines
            if line.strip().partition("=")[0].strip() == "DEEPSEEK_API_KEY"]
    if len(keys) != 1:
        raise ValueError
    key = keys[0]
    if key[:1] in ("'", '"') and key[-1:] == key[:1]:
        key = key[1:-1]
    if not re.fullmatch(r"sk-[a-zA-Z0-9_-]{8,256}", key):
        raise ValueError
    return ModelSettings("deepseek", MODEL, "https://api.deepseek.com", SecretStr(key))


def still_current(args, approval):
    """Recheck after material checks and between trials. Never reopen a cohort."""
    try:
        return (approval.revision == detect_agent_code_revision(ROOT)
                and _ci(args.ci_receipt, approval.revision) == approval.receipt_sha256
                and _price(args.price_snapshot, Decimal(args.budget_cny)) == approval.price_sha256
                and approval.model == _model(args.env_file))
    except (OSError, RuntimeError, KeyError, TypeError, ValueError, DecimalException):
        return False


def admit(args):
    """An operator supplies trusted CI and pricing receipts outside the source tree."""
    gates = {"--cohort-dir": args.cohort_dir, "--price-snapshot": args.price_snapshot,
             "--env-file": args.env_file, "--ci-receipt": args.ci_receipt,
             "--budget-cny": args.budget_cny, "--confirm-real": args.confirm_real}
    missing = [key for key, value in gates.items() if not value]

    def refused(reason):
        return dict(status="NOT_STARTED", reason=reason, missing=missing,
                    api_requests=0, started=0, arm=args.arm)

    reason = "invalid_path"
    try:
        dest = args.cohort_dir
        for path in (dest, args.price_snapshot, args.env_file, args.ci_receipt):
            if not path:
                continue
            if _device_path(path):
                return refused("invalid_cohort" if path is dest else reason)
            if _legacy(path) or _legacy(path.resolve()):
                return refused("legacy_ledger")
        if dest and (not _outside(dest) or dest.exists()):
            return refused("invalid_cohort")
        global_budget = None
        ledger = args.ledger_dir
        if args.cohort == "main16":
            if not args.real or args.arm != "C0" or args.batch not in BATCHES:
                return refused("invalid_main_batch")
            if (not ledger or not _outside(ledger) or (dest and _overlaps(ledger, dest))
                    or (ledger.exists() and not ledger.is_dir())):
                return refused("invalid_ledger")
            reason = "invalid_global_budget"
            cap = Decimal(args.global_budget_cny)
            if not cap.is_finite() or cap <= 0 or cap.as_tuple().exponent < -6 or cap.adjusted() > 18:
                return refused(reason)
            global_budget = int(cap * 1_000_000)
            if global_budget < RESERVE_MICROCNY:
                return refused("insufficient_global_reservation")
        elif any(v is not None for v in (ledger, args.batch, args.global_budget_cny)):
            return refused("unexpected_main_options")
        reason = "invalid_budget"
        if args.budget_cny is not None:
            budget = Decimal(args.budget_cny)
            if not budget.is_finite() or budget <= 0 or budget.as_tuple().exponent < -6:
                return refused(reason)
        if not args.real:
            if any(gates.values()) or not (args.dry_run or args.fake_model):
                return refused("explicit_offline_mode_required")
            return None
        if missing:
            return refused("missing_gates")
        if args.arm not in ARMS or args.confirm_real is not True:
            return refused("invalid_authorization")
        ceiling = Decimal(len(PANEL) * TRIAL_LIMIT_MICROCNY) / 1_000_000
        limit = min(budget, ceiling) * 1_000_000
        if limit < start_reserve(args.arm):
            return refused("insufficient_reservation")
        reason = "invalid_ci"
        revision = detect_agent_code_revision(ROOT)
        receipt = _ci(args.ci_receipt, revision)
        reason = "invalid_price"
        price = _price(args.price_snapshot, budget)
        reason = "invalid_env"
        return Approval(dest, revision, _model(args.env_file), int(limit), price, receipt, args.arm, global_budget, ledger)
    except (OSError, RuntimeError, KeyError, TypeError, ValueError, DecimalException):
        return refused(reason)


class LedgerRefusal(ValueError):
    """Only constant, operator-safe reasons may cross the dispatch boundary."""


@dataclass
class SlotLedger:
    path: Path
    batch: str
    revision: str
    prior: int
    budget: int
    effective: int
    contents: bytes

    def append(self, event, task_id, **fields):
        row = dict(event=event, task_id=task_id, batch_id=self.batch, revision=self.revision,
                   timestamp=datetime.now(timezone.utc).isoformat(), **fields)
        data = (json.dumps(row, allow_nan=False) + "\n").encode()
        if not _outside(self.path.parent):
            raise ValueError
        if _regular(self.path) != self.contents:
            raise ValueError("ledger changed under lock")
        with self.path.open("ab") as stream:
            if stream.write(data) != len(data):
                raise OSError("partial ledger write")
            stream.flush()
            os.fsync(stream.fileno())
        self.contents += data


def _history(raw, batch):
    if raw and not raw.endswith(b"\n"):
        raise LedgerRefusal("partial_ledger")
    used, pending, prior = set(), None, 0
    for line in raw.splitlines():
        row = json.loads(line, object_pairs_hook=_unique)
        if type(row) is not dict:
            raise LedgerRefusal("invalid_ledger")
        if row.get("unknown", False) is not False:
            raise LedgerRefusal("unknown_spend")
        task = row["task_id"]
        key = (task, row["batch_id"], row["revision"])
        if (task not in {p.task_id for p, _ in BATCHES[key[1]]}
                or not re.fullmatch("[0-9a-f]{40}", key[2])
                or datetime.fromisoformat(row["timestamp"]).tzinfo is None):
            raise LedgerRefusal("invalid_ledger")
        if row["event"] == "CLAIMED" and pending is None and task not in used:
            pending = key
            used.add(task)
        elif row["event"] == "FINISHED" and pending == key:
            cost = row["settled_microcny"]
            if (type(cost) is not int or not 0 <= cost <= TRIAL_LIMIT_MICROCNY
                    or type(row["held_microcny"]) is not int or row["held_microcny"] != 0
                    or row["unknown"] is not False or type(row["resolved"]) is not bool
                    or row["status"] != "finished" or row["cleanup_status"] != "CLEANED"):
                raise LedgerRefusal("unsettled_ledger")
            prior += cost
            pending = None
        else:
            raise LedgerRefusal("invalid_ledger")
    if pending:
        raise LedgerRefusal("dangling_claim")
    if used.intersection(p.task_id for p, _ in BATCHES[batch]):
        raise LedgerRefusal("duplicate_slot")
    return prior


@contextmanager
def slot_ledger(args, approval):
    """Serialize the complete batch, including balance replay and crash recovery checks."""
    directory = getattr(approval, "ledger_dir", args.ledger_dir)
    if (directory != args.ledger_dir
            or not _outside(directory) or not _outside(approval.directory)
            or _overlaps(directory, approval.directory)):
        raise LedgerRefusal("invalid_ledger")
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / "main16-slots.jsonl"
    fresh = not (directory / "batch-owner.lock").exists()
    with closing(BatchJournalLock(directory, create=fresh)):
        if fresh and not path.exists():
            path.touch(mode=0o600, exist_ok=False)
        raw = _regular(path)
        prior = _history(raw, args.batch)
        effective = min(approval.budget, approval.global_budget - prior)
        if effective < RESERVE_MICROCNY:
            raise LedgerRefusal("insufficient_global_reservation")
        yield SlotLedger(path, args.batch, approval.revision.commit_sha, prior, approval.global_budget, effective, raw)
