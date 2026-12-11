"""Observe public pytest phases, scientific ABI and complete dependency origins."""
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,'/trusted')
from cases import FILES
from fixed_runtime import ABI_CHECKS,IMPORTS,VERSIONS


def origins(manifest, source):
    result={};bad=[]
    for name,module in list(sys.modules.items()):
        package=name.split('.')[0]
        if package not in ('xarray','dask','distributed','tornado','bokeh','pandas','numpy','scipy','pytest','_pytest'):
            continue
        filename=getattr(module,'__file__',None)
        if not filename:continue
        path=Path(filename).resolve();value=hashlib.sha256(path.read_bytes()).hexdigest()
        result[name]={'path':str(path),'sha256':value}
        if package=='xarray':
            root=Path('/work/candidate');expected=source
        elif package in ('dask','distributed','tornado','bokeh','pandas'):
            folder='binary' if package=='pandas' else 'deps'
            root=Path('/materials')/folder;expected=manifest[folder]
        else:
            root=Path(sys.prefix)/'lib/python3.10/site-packages';expected=None
        if (not path.is_relative_to(root) or expected is not None
                and expected.get(path.relative_to(root).as_posix())!=value):bad.append(name)
    return result,bad


def main():
    if not sys.flags.isolated or not sys.flags.no_site or sys.version.split()[0]!='3.10.15':
        raise ValueError('observer_startup')
    work=Path('/work/candidate');root=Path('/materials')
    site=Path(sys.prefix)/'lib/python3.10/site-packages'
    sys.path[:0]=[str(root/'binary'),str(root/'deps'),str(work),str(site)]
    os.chdir(work)
    manifest=json.loads((root/'manifest.json').read_bytes())
    source={p.relative_to(work).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in work.rglob('*') if p.is_file()}
    checks={}
    modules={}
    for name in IMPORTS:
        modules[name]=importlib.import_module(name);checks['import:'+name]=True
    np=modules['numpy'];pd=modules['pandas'];xr=modules['xarray']
    versions={n:importlib.import_module(n).__version__ if n!='tornado' else modules[n].version for n in VERSIONS}
    abi=int(np.core.multiarray._get_ndarray_c_version())
    checks.update({'numpy-c-abi':abi==16777225,
        'pandas-numeric':bool(pd.Series([1,2]).sum()==3),
        'scipy-linalg':bool(modules['scipy.linalg'].det(np.eye(2))==1.0),
        'dask-synchronous':bool(modules['dask.array'].arange(3).sum().compute(scheduler='synchronous')==3),
        'xarray-dataset':bool(xr.Dataset({'a':('n',[1,2])})['a'].sum().item()==3),
        'pandas-xarray-interop':bool(pd.Series([1,2]).to_xarray().sum().item()==3),
        'fixed-compat-versions':all(versions[n]==VERSIONS[n] for n in ('bokeh','distributed','tornado')),
        'fixed-image-foundations':versions==VERSIONS,
        'no-tornado-native-extension':'tornado.speedups' not in sys.modules})
    before,bad_before=origins(manifest,source)
    checks['complete-import-origins']=not bad_before
    if set(checks)!=set(ABI_CHECKS) or not all(checks.values()):raise ValueError('observer_abi_checks')
    import pytest
    ids=[];reports=[]
    class Observer:
        def pytest_collection_finish(self,session):ids.extend(item.nodeid for item in session.items)
        def pytest_runtest_logreport(self,report):
            detail=list(report.longrepr) if report.skipped and not hasattr(report,'wasxfail') and isinstance(report.longrepr,tuple) else None
            reports.append([report.nodeid,report.when,report.outcome,getattr(report,'wasxfail',None),detail])
    code=pytest.main(['-rA',*FILES],plugins=[Observer()])
    after,bad_after=origins(manifest,source)
    checks['complete-import-origins']=not bad_before and not bad_after
    checks['no-tornado-native-extension']='tornado.speedups' not in sys.modules
    value={'ids':ids,'reports':reports,'exit_code':int(code),'origins':after,'origins_before':before,
        'bad_origins':sorted(set(bad_before+bad_after)),'test_argv':['pytest','-rA',*FILES],
        'native_tests_run':True,'versions':versions,'numpy_abi':abi,'abi_checks':checks,
        'startup':{'isolated':True,'no_site':True}}
    Path('/work/observation.json').write_text(json.dumps(value),encoding='utf-8')
    return int(code)


if __name__=='__main__':raise SystemExit(main())
