"""SymPy reporter events, pinned to 516fa83e runtests.py and b8d53321 logs.

The public facade validates bounds/encoding first. Progress is an outcome;
traceback headings are failure evidence, not a second outcome. No code runs.
"""
from collections import Counter
from dataclasses import dataclass, field
import re

_TOKENS = {'ok': 'PASSED', 'F': 'FAILED', 'E': 'ERROR', 'f': 'XFAIL',
           'X': 'XPASS', 's': 'SKIPPED', 'K': 'SKIPPED', 'w': 'SKIPPED',
           'T': 'ERROR', 'XFAIL': 'XFAIL', 'SKIP': 'SKIPPED'}
_COUNTERS = {'PASSED': 'passed', 'FAILED': 'failed', 'ERROR': 'exceptions',
             'SKIPPED': 'skipped', 'XFAIL': 'expected to fail',
             'XPASS': 'expected to fail but passed'}


@dataclass
class _File:
    expected: int
    statuses: list[str] = field(default_factory=list)
    verdict: str | None = None


def read_sympy_events(log: str) -> tuple[tuple[tuple[str, str, str], ...], tuple[str, ...]]:
    """Read exact events and, for file-structured logs, the entire count closure.

Bare progress-only fixtures retain their old meaning. Once a file header is
present, every file needs its advertised number of outcomes and a verdict,
and the complete (possibly wrapped) final summary must agree with all outcomes,
including cases outside the caller's frozen subset. Duplicate events fail.
"""
    events, details, files, seen, issues = [], [], {}, {}, set()
    context, summary_seen = '', False
    for raw in log.split('\n'):
        if len(raw) > 65536:
            issues.add('line_limit'); continue
        line = raw.strip()
        if 'tests finished:' in line:
            summary_seen = True
            continue
        header = re.fullmatch(r'(.+\.py)\[([0-9]{1,5})\]\s*(?:\[(OK|FAIL)\])?', line)
        if header:
            if summary_seen or (not files and events):
                issues.add('progress_outside_file')
            context, count, verdict = header.groups()
            if (int(count) > 10000 or len(files) >= 10000 or context in files
                    or context.startswith('/') or any(p in ('', '.', '..') for p in context.split('/'))):
                issues.add('invalid_file_header')
            else:
                files[context] = _File(int(count), verdict=verdict)
            continue
        if re.match(r'.+\.py\[', line):
            issues.add('invalid_file_header'); continue
        detail = re.fullmatch(r'_+\s+(.+\.py):(\S+)\s+_+', line)
        if detail:
            if summary_seen: issues.add('late_event')
            path, identity = detail.groups()
            details.append((identity, path+':'+identity))
            if len(details) > 10000:
                issues.add('case_limit'); break
            continue
        verdict = re.search(r'(?:^|\s+)\[(OK|FAIL)\]$', line)
        body = line[:verdict.start()].rstrip() if verdict else line
        progress = re.fullmatch(r'(test_\S+)\s+(ok|F|E|f|X|s|K|w|T|XFAIL|SKIP)', body)
        if progress:
            if summary_seen: issues.add('late_event')
            identity, token = progress.groups()
            status, origin = _TOKENS[token], context+':'+identity
            if origin in seen:
                issues.add('duplicate_case')
            else:
                seen[origin] = status
            events.append((identity, status, origin))
            if files:
                section = files.get(context)
                if section is None or section.verdict is not None:
                    issues.add('progress_outside_file')
                else:
                    section.statuses.append(status)
            if len(events) > 10000:
                issues.add('case_limit'); break
        elif body.startswith('test_'):
            issues.add('invalid_case_line')
        if verdict:
            if summary_seen: issues.add('late_event')
            section = files.get(context)
            if section is None or section.verdict is not None:
                issues.add('invalid_file_verdict')
            else:
                section.verdict = verdict[1]

    detail_seen = set()
    for identity, origin in details:
        if origin in detail_seen:
            issues.add('duplicate_traceback')
        detail_seen.add(origin)
        if seen.get(origin) not in ('ERROR', 'FAILED'):
            # Preserve rejection of PASS + heading and unknown failure origins.
            issues.add('conflicting_case')
            events.append((identity, 'FAILED', origin))

    summary_count = log.count('tests finished:')
    if files:
        for section in files.values():
            if len(section.statuses) != section.expected:
                issues.add('file_case_count_mismatch')
            expected = 'FAIL' if any(s in ('FAILED', 'ERROR') for s in section.statuses) else 'OK'
            if section.verdict != expected:
                issues.add('file_verdict_mismatch')
        if summary_count != 1:
            issues.add('summary_mismatch')
        else:
            start = log.index('tests finished:')
            summary = re.match(r'tests finished:\s*(.*?)\bin\s+[0-9]+(?:\.[0-9]+)?\s+seconds\b',
                               log[start:start+4096], re.S)
            counts = {}
            if summary:
                for part in summary[1].split(','):
                    part = ' '.join(part.split())
                    if not part: continue
                    count = re.fullmatch(r'([0-9]{1,5}) (passed|failed|skipped|exceptions|expected to fail but passed|expected to fail)', part)
                    if not count or count[2] in counts:
                        issues.add('summary_mismatch')
                    else:
                        counts[count[2]] = int(count[1])
            actual = Counter(_COUNTERS[status] for _, status, _ in events)
            if not summary or 'passed' not in counts or dict(actual) != {k:v for k,v in counts.items() if v}:
                issues.add('summary_mismatch')
    elif summary_count:
        issues.add('summary_without_file')
    return tuple(events), tuple(sorted(issues))
