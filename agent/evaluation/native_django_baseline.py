"""Strict baseline traceback projection for audited django__django-15252 logs.

Removes only the two exact duplicate unittest traceback header lines after
verifying bounded encoding, exact case progress, exception types, and summary
totals. Grants no execution, post-phase, or general Django parser authority.
"""
import re

from agent.evaluation.native_log import MAX_LOG_BYTES
from agent.evaluation.native_task_spec import NativeTaskSpec


DJANGO15252_TASK_ID = 'django__django-15252'
DJANGO15252_ROW_SHA256 = '200772f4872d27ebd870d676acd75648f0faefd612303823d5ba671d2c47e181'
MIGRATION_CASE = 'test_migrate_skips_schema_creation (migrations.test_executor.ExecutorTests)'
MIGRATION_LABEL = 'The django_migrations table is not created if there are no migrations'
SCHEMA_CASE = 'test_migrate_test_setting_false_ensure_schema (backends.base.test_creation.TestDbCreationTests)'
MIGRATION_EXCEPTION = 'django.db.migrations.exceptions.MigrationSchemaMissing'
EXPECTED_HEADERS = ('ERROR: ' + MIGRATION_CASE, 'FAIL: ' + SCHEMA_CASE)
MIGRATION_FINAL = (
    MIGRATION_EXCEPTION
    + ': Unable to create the django_migrations table (table "django_migrations" already exists)'
)
SCHEMA_FINAL = (
    "AssertionError: Expected 'ensure_schema' to not have been called. Called 1 times.",
    'Calls: [call()].',
)


def _details(lines: list[str]) -> list[str]:
    return [line for line in lines if line and set(line) not in ({'-'}, {'='})]


def project_django15252_baseline_log(
    spec: NativeTaskSpec, log: str
) -> tuple[str, dict[str, tuple[str, str]]]:
    """Strip only the two audited duplicate traceback headings on baseline.

    The original verbose outcomes, error types, and traceback bodies are
    retained verbatim. Any header, exception, total, or control-character
    deviation raises ValueError so callers fail closed.
    """
    if (type(spec) is not NativeTaskSpec
            or spec.instance_id != DJANGO15252_TASK_ID
            or spec.row_sha256 != DJANGO15252_ROW_SHA256
            or spec.parser_id != 'django'):
        raise ValueError('Fixed Django 15252 spec required')
    if type(log) is not str:
        raise ValueError('Invalid Django 15252 diagnostic capture')
    try:
        if len(log) > MAX_LOG_BYTES or len(log.encode('utf-8')) > MAX_LOG_BYTES:
            raise ValueError('Invalid Django 15252 diagnostic capture')
    except UnicodeEncodeError as error:
        raise ValueError('Invalid Django 15252 diagnostic capture') from error
    if '\x1b' in log or any((ord(c) < 32 and c not in '\n\r\t') or 127 <= ord(c) <= 159 for c in log):
        raise ValueError('Invalid Django 15252 diagnostic capture')
    normalized = log.replace('\r\n', '\n')
    if '\r' in normalized:
        raise ValueError('Invalid Django 15252 diagnostic capture')
    lines = normalized.split('\n')
    headers = [i for i, line in enumerate(lines) if line.lstrip().startswith(('ERROR:', 'FAIL:'))]
    if tuple(lines[i] for i in headers) != EXPECTED_HEADERS:
        raise ValueError('Unexpected Django 15252 traceback headings')
    migration, schema = headers
    summaries = [i for i, line in enumerate(lines) if line.startswith('Ran ')]
    if (len(summaries) != 1 or summaries[0] <= schema
            or not re.fullmatch(r'Ran 36 tests in [0-9]+\.[0-9]+s', lines[summaries[0]])
            or lines[summaries[0] + 1:summaries[0] + 3] != ['', 'FAILED (failures=1, errors=1)']):
        raise ValueError('Unexpected Django 15252 completion summary')
    progress = lines[:migration]
    if (progress.count(MIGRATION_CASE) != 1
            or progress[progress.index(MIGRATION_CASE) + 1:progress.index(MIGRATION_CASE) + 2]
            != [MIGRATION_LABEL + ' ... ERROR']
            or progress.count(SCHEMA_CASE + ' ... FAIL') != 1):
        raise ValueError('Unexpected Django 15252 verbose case status')
    migration_body = _details(lines[migration + 1:schema])
    schema_body = _details(lines[schema + 1:summaries[0]])
    traceback = 'Traceback (most recent call last):'
    if (migration_body[-1:] != [MIGRATION_FINAL]
            or tuple(schema_body[-2:]) != SCHEMA_FINAL
            or traceback not in migration_body
            or traceback not in schema_body):
        raise ValueError('Unexpected Django 15252 exception details')
    projected = '\n'.join(line for i, line in enumerate(lines) if i not in headers)
    return projected, {
        'migrations.test_executor.ExecutorTests.test_migrate_skips_schema_creation': (
            'ERROR', MIGRATION_EXCEPTION,
        ),
        'backends.base.test_creation.TestDbCreationTests.test_migrate_test_setting_false_ensure_schema': (
            'FAILED', 'AssertionError',
        ),
    }
