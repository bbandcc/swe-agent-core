"""Byte-only structural view, independent of evaluator answer paths."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from agent.evaluation.native_pytest import profile
from agent.evaluation.native_pytest.view import publish_view


class PytestViewTests(unittest.TestCase):
    def test_parent_mkdir_expiry_stops_before_the_next_file_open(self):
        class ForbiddenWrite(BaseException):pass
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'source';source.mkdir();(source/'README.rst').write_bytes(b'source')
            destination=root/'view';clock=[100.0];opened=[];mkdir=Path.mkdir;open_file=Path.open
            def delayed(path,*args,**kwargs):
                value=mkdir(path,*args,**kwargs)
                if path==destination and kwargs.get('parents'):clock[0]=102.0
                return value
            def guarded(path,*args,**kwargs):
                if path==destination/'README.rst':opened.append(path);raise ForbiddenWrite()
                return open_file(path,*args,**kwargs)
            with patch.object(profile.time,'monotonic',side_effect=lambda:clock[0]),\
                    patch.object(Path,'mkdir',delayed),patch.object(Path,'open',guarded):
                with self.assertRaisesRegex(ValueError,'pytest_data_deadline'):
                    publish_view(source,destination,execution_deadline=101.0)
            self.assertEqual(opened,[]);self.assertFalse((destination/'README.rst').exists())

    def test_complete_visible_source_and_docs_with_structural_exclusions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'source';source.mkdir()
            visible=('src/_pytest/_version.py','src/pytest/__init__.py','doc/guide.rst','examples/other.py','README.rst')
            hidden=('testing/code/test_source.py','examples/tests/x.py','.git/config','src/pytest.egg-info/PKG-INFO','.env.local')
            for name in visible+hidden:
                path=source/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(name.encode())
            view=publish_view(source,root/'view',execution_deadline=time.monotonic()+30)
            self.assertEqual(sorted(p.relative_to(view).as_posix() for p in view.rglob('*') if p.is_file()),sorted(visible))
            with self.assertRaises(ValueError):publish_view(source,source/'nested',execution_deadline=time.monotonic()+30)

    def test_expiry_during_capture_does_not_publish_and_absolute_end_is_not_renewed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'source';source.mkdir();(source/'README.rst').write_bytes(b'source')
            clock=[100.0];read=Path.read_bytes
            def delayed(path):
                value=read(path);clock[0]=102.0;return value
            with patch.object(profile.time,'monotonic',side_effect=lambda:clock[0]),patch.object(Path,'read_bytes',delayed):
                with self.assertRaisesRegex(ValueError,'pytest_data_deadline'):
                    publish_view(source,root/'view',execution_deadline=101.0)
            self.assertFalse((root/'view').exists())
