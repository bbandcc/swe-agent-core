"""Bounded strict research parsing, separate from official SWE-bench grading.

Format references: SWE-bench b8d53321, harness/log_parsers/python.py.
pytest 7.4.0 d9bf9dbe, src/_pytest/terminal.py: XFAIL/XPASS reason separators.
This module neither executes code nor establishes output authenticity.
"""
from dataclasses import dataclass
import re

from agent.evaluation.native_sympy_log import read_sympy_events

PARSERS = frozenset(('pytest', 'pytest-options', 'pytest-options-v2', 'pytest-v2', 'matplotlib',
                     'seaborn', 'django', 'sympy'))
STATUSES = 'PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS'
_STATUS_SET = frozenset(STATUSES.split('|'))
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
MAX_LOG_BYTES = 4 * 1024 * 1024
# pytest 6.2.5 (1569fac603d9), logging.DEFAULT_LOG_FORMAT and terminal capture sections.
PYTEST_LOG_SECTION = re.compile(r'-{3,} Captured log (?:setup|call|teardown) -{3,}')
PYTEST_ERROR_LOG = re.compile(r'ERROR {4}[A-Za-z_][A-Za-z0-9_.-]*:[A-Za-z0-9_.-]+\.py:[0-9]+(?: .*)?')


def _canonical_identity(parser_id, identity):
    if parser_id in ('pytest-options', 'pytest-options-v2'):
        opening = identity.find('[')
        option = identity[opening+1:-1] if opening >= 0 and identity.endswith(']') else ''
        if option.startswith('/') and not option.startswith('//') and '*' not in option and ']' not in option:
            identity = identity[:opening] + '[/' + option.rsplit('/', 1)[-1] + ']'
    elif parser_id == 'matplotlib':
        identity = identity.replace('MouseButton.LEFT', '1').replace('MouseButton.RIGHT', '3')
    return identity


@dataclass(frozen=True)
class NativeLogResult:
    cases: tuple[tuple[str, str], ...]
    issues: tuple[str, ...]
    complete: bool
    strict_passed: bool
    case_origins: tuple[tuple[str, str], ...] = ()


def parse_native_log(parser_id: str, log: str, required_ids: tuple[str, ...]) -> NativeLogResult:
    """Read exact required IDs; never overwrite conflicting or aliased outcomes.

    Repeated identical pytest progress/summary lines are accepted; SymPy rejects
    repeated progress and treats matching traceback titles as evidence only. SKIP/XFAIL/XPASS
    remain non-passing. Unlike official parsers, no missing-ID fallback or
    last-write-wins behavior is used. Callers must independently validate the
    process lifecycle, exit code, image and candidate execution identity, and
    bind case_origins across baseline/post attempts before accepting changes.
    """
    if (type(parser_id) is not str or parser_id not in PARSERS
            or type(log) is not str or type(required_ids) is not tuple
            or not 1 <= len(required_ids) <= 10000
            or any(type(i) is not str or not 1 <= len(i) <= 4096
                   or any(ord(c) < 32 or ord(c) == 127 for c in i) for i in required_ids)
            or len(set(required_ids)) != len(required_ids)):
        raise ValueError('Invalid strict parser configuration')
    issues, outcomes, origins = set(), {}, {}
    required = set(required_ids)

    def result():
        if not required <= outcomes.keys(): issues.add('missing_case')
        cases = tuple((identity, outcomes.get(identity, 'MISSING')) for identity in required_ids)
        complete = not issues
        return NativeLogResult(cases, tuple(sorted(issues)), complete,
                               complete and all(status == 'PASSED' for _, status in cases),
                               tuple((i, origins[i]) for i in required_ids if i in origins))

    try:
        if len(log) > MAX_LOG_BYTES or len(log.encode('utf-8')) > MAX_LOG_BYTES:
            issues.add('output_limit'); return result()
    except UnicodeEncodeError:
        issues.add('invalid_encoding'); return result()
    log = ANSI.sub('', log)
    if any((ord(c) < 32 and c not in '\n\r\t') or 127 <= ord(c) <= 159 for c in log):
        issues.add('invalid_control'); return result()

    def observe(identity, status, origin):
        if identity not in required:
            if status in ('FAILED', 'ERROR'): issues.add('unexpected_failure')
            return
        if identity in origins and origins[identity] != origin:
            issues.add('aliased_case')
        if identity in outcomes and outcomes[identity] != status:
            issues.add('conflicting_case')
            outcomes[identity] = 'CONFLICT'
        else:
            outcomes[identity] = status
        origins[identity] = origin

    if parser_id == 'sympy':
        events, sympy_issues = read_sympy_events(log)
        issues.update(sympy_issues)
        for identity, status, origin in events:
            observe(identity, status, origin)
        return result()

    previous, captured_log = None, False
    for raw_line in log.split('\n'):
        if len(raw_line) > 65536:
            issues.add('line_limit'); continue
        line = ANSI.sub('', raw_line).strip()
        if any(ord(c) < 32 and c != '\t' or ord(c) == 127 for c in line):
            issues.add('invalid_control'); continue
        if parser_id == 'django':
            if ' ... ' in line:
                previous, tail = line.split(' ... ', 1)
                token = tail.strip().split(' ', 1)[0]
                status = {'ok': 'PASSED', 'OK': 'PASSED', 'FAIL': 'FAILED',
                          'ERROR': 'ERROR', 'skipped': 'SKIPPED'}.get(token)
                if status: observe(previous, status, previous); previous = None
            elif line in ('ok', 'OK') and previous:
                observe(previous, 'PASSED', previous); previous = None
            else:
                match = re.fullmatch(r'(FAIL|ERROR):\s+(.+)', line)
                if match:
                    status, identity = match.groups()
                    observe(identity, 'FAILED' if status == 'FAIL' else 'ERROR', identity)
            continue
        if PYTEST_LOG_SECTION.fullmatch(line):
            captured_log = True
            continue
        if line.startswith(('===', '___', '---')) and line.endswith(('===', '___', '---')):
            captured_log = False
        # Recognize only the default logger record inside its captured section.
        # Real unknown test ERROR/FAILED outcomes still reach observe below.
        if captured_log and PYTEST_ERROR_LOG.fullmatch(line):
            continue
        match = re.fullmatch(r'(' + STATUSES + r')\s+(.+)', line)
        if match:
            status, identity = match.groups()
            if status in ('XFAIL', 'XPASS'):
                separator = ' - ' if status == 'XFAIL' else ' '
                matches = [(identity, None)] if _canonical_identity(parser_id, identity) in required else []
                # Every boundary is a candidate, including those inside params;
                # only complete known IDs can select it. Do not scan the roster
                # for every unrelated summary line.
                boundary = identity.find(separator)
                boundaries = 0
                while boundary >= 0:
                    boundaries += 1
                    if boundaries > 4096:
                        issues.add('summary_boundary_limit'); break
                    node = identity[:boundary]
                    if _canonical_identity(parser_id, node) in required:
                        matches.append((node, identity[boundary + len(separator):]))
                    boundary = identity.find(separator, boundary + 1)
                if boundaries > 4096: continue
                if (status == 'XFAIL' and identity.endswith(' -')
                        and _canonical_identity(parser_id, identity[:-2]) in required):
                    matches.append((identity[:-2], ''))
                if len(matches) > 1:
                    issues.add('ambiguous_case'); continue
                if matches:
                    identity, reason = matches[0]
                    if reason is not None and (not 1 <= len(reason) <= 4096
                            or not reason.strip() or any(not c.isprintable() for c in reason)):
                        issues.add('invalid_summary_reason'); continue
            if status in ('FAILED', 'ERROR'):
                # Diagnostics begin outside parameter brackets. In particular,
                # PASSED parameter IDs containing ' - ' must stay intact.
                depth = 0
                for index, char in enumerate(identity):
                    if char == '[': depth += 1
                    elif char == ']': depth = max(0, depth - 1)
                    elif depth == 0 and identity[index:index+3] == ' - ':
                        identity = identity[:index]; break
        elif parser_id in ('pytest-v2', 'pytest-options-v2', 'seaborn'):
            body = line
            opening = body.rfind('[')
            if body.endswith('%]') and opening > 0 and body[opening-1].isspace():
                percentage = body[opening+1:-2].strip()
                if percentage.isascii() and percentage.isdecimal() and len(percentage) <= 3:
                    body = body[:opening].rstrip()
            parts = body.rsplit(None, 1)
            if len(parts) != 2 or parts[1] not in _STATUS_SET: continue
            identity, status = parts
        else:
            continue
        origin = identity
        identity = _canonical_identity(parser_id, identity)
        observe(identity, status, origin)
    return result()
