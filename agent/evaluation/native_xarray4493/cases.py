"""Concrete phase evidence for four complete Xarray4493 test files."""
FILES = ('xarray/tests/test_dask.py', 'xarray/tests/test_dataset.py',
         'xarray/tests/test_interp.py', 'xarray/tests/test_variable.py')


def summarize(ids, reports):
    if (type(ids) is not list or not 1 <= len(ids) <= 8192
            or any(type(n) is not str or len(n) > 4096
                   or not any(n.startswith(p + '::') for p in FILES)
                   or any(ord(c) < 32 or ord(c) == 127 for c in n) for n in ids)
            or len(set(ids)) != len(ids)
            or type(reports) is not list or len(reports) > 3 * len(ids)):
        raise ValueError('invalid_case_roster')
    grouped = {node: {} for node in ids}
    for row in reports:
        if type(row) is not list or len(row) != 5:
            raise ValueError('invalid_phase_schema')
        node, phase, outcome, xfail, detail = row
        if (type(node) is not str or node not in grouped or type(phase) is not str or phase not in ('setup', 'call', 'teardown')
                or outcome not in ('passed', 'failed', 'skipped') or phase in grouped[node]
                or xfail is not None and (type(xfail) is not str or len(xfail) > 4096)):
            raise ValueError('invalid_phase_identity')
        grouped[node][phase] = (outcome, xfail, detail)
    cases = {}; skips = []; xfails = []; xpasses = []
    for node in ids:
        phases = grouped[node]
        if ('setup' not in phases or 'teardown' not in phases
                or ('call' in phases) != (phases['setup'][0] == 'passed')):
            raise ValueError('incomplete_phases')
        if any(row[0] == 'failed' for row in phases.values()):
            status = 'ERROR' if any(phases[p][0] == 'failed' for p in ('setup', 'teardown')) else 'FAILED'
        elif any(row[0] == 'skipped' for row in phases.values()):
            skipped = [row for row in phases.values() if row[0] == 'skipped']
            if len(skipped) != 1 or phases['teardown'][0] != 'passed':
                raise ValueError('invalid_skip_phase')
            _, reason, detail = skipped[0]
            if reason is not None:
                status = 'XFAIL'; xfails.append((node, reason))
            else:
                if not isinstance(detail, list) or len(detail) != 3:
                    raise ValueError('missing_skip_identity')
                status = 'SKIPPED'; skips.append((node, *detail))
        elif phases.get('call', (None, None))[1] is not None:
            status = 'XPASS'; xpasses.append((node, phases['call'][1]))
        else:
            status = 'PASSED'
        cases[node] = status
    return {'cases': cases, 'skips': sorted(skips), 'xfails': sorted(xfails), 'xpasses': sorted(xpasses)}
