"""Privately materialize reviewed native inputs without running author or gold graphs."""

from dataclasses import asdict, dataclass, replace
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
from time import monotonic
from typing import Callable

from agent.evaluation.native_flask5063 import candidate as flask
from agent.evaluation.native_generic_runner import reviewed_runner_profile_for_task
from agent.evaluation.native_nontls_profile import FLASK5063, SKLEARN13496, SYMPY14308, XARRAY4094, XARRAY4493
from agent.evaluation.native_sympy14308_materials import Sympy14308Materials, freeze_materials
from agent.evaluation.native_task_spec import NativeTaskSpec, prepare_native_task
from agent.evaluation.native_xarray4094 import verify_projection
from agent.evaluation.native_xarray4493 import profile as xarray, publish_view
from agent.evaluation.native_xarray4493.archive import MaterialArchive, validate_material_archive
from agent.evaluation.native_xarray4493.materials import validate_materials
from agent.evaluation.r8_controls import PANEL, ROOT
from agent.evaluation.repository_observer import tree_fingerprint

# These three concrete runners pin the full spec independently of the R6 registry.
SPECIAL_ROWS = {
    FLASK5063: "eb16be1b2f352d2aefd065e7221279d05ca974255de33a35b95194675e5f197b",
    SYMPY14308: "0b3df4bed924d8d9b45d132b4e54e51293088efd169351ea820422d0b8f5fe82",
    XARRAY4493: "955abd4a030be374c2d7232b96889a53aa5d06e6239d852fd3f7c123ec252fa1",
}
ARCHIVE_SHA = "d8ac7d28698ca5c549ed4eb19490453dd8d614945b963e73d630a028db308406"


@dataclass(frozen=True)
class Materials:
    baseline: Path
    support: dict | None = None
    pandas_root: Path | None = None
    sympy: Sympy14308Materials | None = None
    archive: MaterialArchive | None = None
    materials_root: Path | None = None
    manifest: bytes | None = None


@dataclass(frozen=True)
class Work:
    task: NativeTaskSpec
    prompt: str
    test_patch: bytes
    bundle: Callable
    prepared: Materials | None = None

    def prepare(self, root):
        profile = reviewed_runner_profile_for_task(self.task)
        return replace(self, prepared=self.bundle(root, profile))


def build_materials(root, profile, *, build, task, image, cache, patch, pins):
    """Stage one fixed baseline and its private observer inputs before opening the model."""
    baseline = root / "baseline"
    end = monotonic() + 180
    if pins is XARRAY4493:
        source = cache / "x4a-e9a64ab917/i"
        validate_materials(source, execution_deadline=end)
        manifest = (source / "manifest.json").read_bytes()
        archive = validate_material_archive(cache / "xarray-material-archive-20261204/fixed-materials.tar",
                                            manifest, execution_deadline=end)
        if (archive.sha256 != ARCHIVE_SHA or archive.manifest_sha256 != xarray.MATERIAL_MANIFEST
                or xarray.sha(manifest) != xarray.MATERIAL_MANIFEST or xarray.sha(patch) != xarray.TEST_PATCH
                or xarray.sha(xarray.encoded(asdict(task))) != xarray.SPEC):
            raise ValueError("fixed Xarray materials required")
        publish_view(source / "source", baseline, execution_deadline=end)
        return Materials(baseline, archive=archive, materials_root=source, manifest=manifest)
    if pins is FLASK5063:
        flask.member_spec(task)
        source = cache / "fn-6c5471e22c/baseline"
        if tree_fingerprint(source) != flask.MODEL_TREE_SHA256 or sha256(patch).hexdigest() != flask.TEST_PATCH_SHA256:
            raise ValueError("fixed Flask materials required")
        return Materials(shutil.copytree(source, baseline))
    if pins is SYMPY14308:
        source = cache / "sn-abe138de32"
        trusted = source / "original/container/trusted"
        frozen = freeze_materials(task=task, baseline_root=source / "baseline",
                                  source_archive=trusted / "source.tar", wheel=trusted / "mpmath.whl",
                                  test_patch=patch, execution_deadline=end)
        return Materials(shutil.copytree(source / "baseline", baseline), sympy=frozen)
    actual, support, extra = build(task.instance_id, task, image, cache, root)
    if actual != baseline or not support or pins is not profile.pins:
        raise ValueError("unexpected materials")
    if pins is XARRAY4094:
        verify_projection(pins, extra)
    elif extra is not None:
        raise ValueError("unexpected extra mount")
    return Materials(baseline, support, extra)


LEDGER_SHA = "5d409781e5f73b905e5603c39a8e90fd32758c550e3b5264ad865160183df080"


def check_legacy(path, selected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != LEDGER_SHA:
        raise ValueError("legacy ledger drift")
    used = {json.loads(line).get("task_id") for line in raw.splitlines()}
    if any(pins.task_id in used for pins, _ in selected):
        raise ValueError("legacy slot used")


def load_panel(selected=PANEL):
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
    check_legacy(cache / "native-unhinted20-four-cny-v1/batch.jsonl", selected)
    readiness = checks.run_preflight(cache, check_docker=True)
    if not readiness["ready_for_r8_gates"] or not readiness["docker_images_checked"]:
        raise ValueError("preflight refused")
    images = json.loads((ROOT / "research/expansion-20261113/ENVIRONMENT_READINESS.json").read_bytes())
    manifest = json.loads((cache / "benchmark-20-20261119/prepared/manifest.private.json").read_bytes())
    if manifest["manifest_digest"] != checks.FROZEN:
        raise ValueError("manifest drift")
    panel = []
    for pins, commit in selected:
        task_id = pins.task_id
        image, = (item for item in images["tasks"] if item["instance_id"] == task_id)
        entry, = (item for item in manifest["tasks"] if item["instance_id"] == task_id)
        row = manifest["evaluator_rows"][task_id]
        task = prepare_native_task(row, expected_row_sha256=entry["row_sha256"])
        profile = reviewed_runner_profile_for_task(task)
        expected = SPECIAL_ROWS.get(pins)
        if expected is None and profile is not None and profile.pins is pins:
            expected = profile.expected_row_sha256
        patch = row["test_patch"].encode()
        if image["base_commit"] != commit:
            raise ValueError("base commit drift")
        # SymPy 14308 runs its archived source in the reviewed Python 3.6 carrier.
        if pins is SYMPY14308:
            image, = (item for item in images["tasks"] if item["instance_id"] == SKLEARN13496.task_id)
        if (task_id not in readiness["unused_slots"] or task.base_commit != commit
                or task.instance_id != task_id or not patch.strip() or task.row_sha256 != expected
                or image["pinned_reference"] != pins.image):
            raise ValueError("panel drift")
        panel.append(Work(task, row["problem_statement"], patch,
                          partial(build_materials, build=recipes._build_task_bundle, task=task,
                                  image=image, cache=cache, patch=patch, pins=pins)))
    return panel
