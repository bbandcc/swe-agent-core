"""Private, read-only adapter for the four pre-registered R6 guest recipes."""

from dataclasses import dataclass
from functools import partial
import json
import sys
from typing import Callable

from agent.evaluation.native_generic_runner import reviewed_runner_profile_for_task
from agent.evaluation.native_task_spec import NativeTaskSpec, prepare_native_task
from agent.evaluation.r8_controls import PANEL, ROOT


@dataclass(frozen=True)
class Work:
    task: NativeTaskSpec
    prompt: str
    test_patch: bytes
    bundle: Callable


def _bundle(build, task, image, cache, root, profile):
    baseline, support, extra = build(task.instance_id, task, image, cache, root)
    if extra is not None or baseline != root / "baseline" or task.instance_id != profile.pins.task_id:
        raise ValueError("unexpected materials")
    return baseline, support


def load_panel():
    # This private checkout is required only after all local authorizations.
    # Import just the R6 material builder. Never invoke its author/gold graph.
    saved = sys.path[:]
    try:
        from research.continuation_20261215 import check_r8_readiness as checks
        from research.continuation_20261215 import run_r6_docker_closure as recipes
    finally:
        sys.path[:] = saved
    if checks.ROOT != ROOT or recipes.ROOT != ROOT:
        raise ValueError("foreign recipes")
    cache = ROOT / ".research-cache"
    readiness = checks.run_preflight(cache, check_docker=True)
    if not readiness["ready_for_r8_gates"] or not readiness["docker_images_checked"]:
        raise ValueError("preflight refused")
    images = json.loads((ROOT / "research/expansion-20261113/ENVIRONMENT_READINESS.json").read_bytes())
    manifest = json.loads((cache / "benchmark-20-20261119/prepared/manifest.private.json").read_bytes())
    if manifest["manifest_digest"] != checks.FROZEN:
        raise ValueError("manifest drift")
    panel = []
    for pins, commit in PANEL:
        task_id = pins.task_id
        image, = (item for item in images["tasks"] if item["instance_id"] == task_id)
        entry, = (item for item in manifest["tasks"] if item["instance_id"] == task_id)
        row = manifest["evaluator_rows"][task_id]
        task = prepare_native_task(row, expected_row_sha256=entry["row_sha256"])
        profile = reviewed_runner_profile_for_task(task)
        if (task_id not in readiness["unused_slots"] or task.base_commit != commit
                or image["base_commit"] != commit or image["pinned_reference"] != pins.image
                or profile is None or profile.pins is not pins or not profile.expected_row_sha256):
            raise ValueError("panel drift")
        panel.append(Work(task, row["problem_statement"], row["test_patch"].encode(),
                          partial(_bundle, recipes._build_task_bundle, task, image, cache)))
    return panel
