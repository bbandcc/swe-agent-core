"""Fixed Xarray4493 data identity; this package grants no execution."""
import hashlib
import json
import math
import time

TASK = 'pydata__xarray-4493'
BASE = 'a5f53e203c52a7605d5db799864046471115d04f'
IMAGE = 'swebench/sweb.eval.x86_64.pydata_1776_xarray-4493@sha256:91dbe578c878ea0e7ca979bcbefd7729c048d50e69965a5e6bb442450f1db3de'
SOURCE = 'fc6c9bb073962ce918ddcf5943053861bcdeb20696171661bf5eb227f488a9e1'
FULL_TREE = '868f9a1845bf03f7eaf5692e7f6831a6db935039a56bac7381fe7ecbae0440db'
SPEC = 'f45d52921a67dabca51ed91fb323c40d24173c7bc02691c666f45139ae79b7c4'
TEST_PATCH = 'c39c7c8cebace60e973e36a1691c3b969f6a75994088cb1a939bb1f840ccbe48'
MATERIAL_MANIFEST = 'f6dc09cd0a583a0c4f700a0e2cb6d2f95f09222a34ae918b45da15610780cfda'


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encoded(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def check_deadline(end: float) -> None:
    if type(end) not in (int, float) or not math.isfinite(end):
        raise ValueError('finite_xarray4493_data_deadline_required')
    if time.monotonic() >= end:
        raise ValueError('xarray4493_data_deadline')

BASELINE = 'b8298c9610830b702b94bf4cabafc8359e562d78af951d02ed49299ea0b7188a'
