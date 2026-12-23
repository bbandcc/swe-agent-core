"""Trusted local inputs. No HTTP, output creation or credential mutation here."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from hashlib import sha256
import json
from pathlib import Path
import re
import stat

from pydantic import SecretStr

from agent.config import ModelSettings
from agent.evaluation.native_nontls_profile import ASTROPY14995, PYLINT7228, SKLEARN13142, SPHINX8435
from agent.evaluation.pilot_spend import (
    FLASH_WIRE_IDS, INPUT_TOKENS, OUTPUT_TOKENS, RESERVE_MICROCNY,
)
from agent.evaluation.trial_spend import TRIAL_LIMIT_MICROCNY
from agent.runtime import AgentCodeRevision, RunConfig
from agent.runtime.revision import detect_agent_code_revision
from agent.verification import RepairPolicy

ROOT = Path(__file__).resolve().parents[2]
MODEL = "deepseek-v4-flash"
PRICE_SOURCE = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
TARGET = "https://github.com/bbandcc/swe-agent-core"
ARMS = ("C0", "C1", "C2", "C3", "C4")
# Frozen R8 panel, SWE-bench dataset revision 6ec7bb89b9342f664a54a6e0a6ea6501d3437cc2.
PANEL = (
    (SPHINX8435, "5d8d6275a54f2c5fb72b82383b5712c22d337634"),
    (SKLEARN13142, "1c8668b0a021832386470ddf740d834e02c66f69"),
    (PYLINT7228, "d597f252915ddcaaa15ccdfcb35670152cb83587"),
    (ASTROPY14995, "b16c7d12ccbc7b2d20364b89fb44285bcbfede54"),
)


def arm_config(base: RunConfig, arm: str) -> RunConfig:
    """Vary exactly one setting, clearing any inherited experimental overrides."""
    if arm not in ARMS:
        raise ValueError("unknown arm")
    return replace(
        base, last_n_observations=4 if arm == "C1" else None,
        research_round_limit=3 if arm == "C2" else None,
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


def _regular(path):
    if not path or _legacy(path) or ".." in path.parts or _legacy(path.resolve()):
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
        for path in (args.cohort_dir, args.price_snapshot, args.env_file, args.ci_receipt):
            if path and (_legacy(path) or _legacy(path.resolve())):
                return refused("legacy_ledger")
        dest = args.cohort_dir
        if dest and (not dest.is_absolute() or ".." in dest.parts or dest.exists()
                     or dest.is_relative_to(ROOT) or not dest.parent.is_dir()
                     or any(p.is_symlink() or p.is_junction() for p in (dest, *dest.parents))
                     or dest.resolve() != dest):
            return refused("invalid_cohort")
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
        if limit < RESERVE_MICROCNY:
            return refused("insufficient_reservation")
        reason = "invalid_ci"
        revision = detect_agent_code_revision(ROOT)
        receipt = _ci(args.ci_receipt, revision)
        reason = "invalid_price"
        price = _price(args.price_snapshot, budget)
        reason = "invalid_env"
        return Approval(dest, revision, _model(args.env_file), int(limit), price, receipt, args.arm)
    except (OSError, RuntimeError, KeyError, TypeError, ValueError, DecimalException):
        return refused(reason)
