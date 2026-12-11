"""Public USTAR DATA seam; synthetic archives never grant execution admission."""
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import time
import unittest

from agent.evaluation.native_xarray4493.archive import validate_material_archive


class MaterialArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / 'materials.tar'
        self.data = {'binary/b.data': b'B', 'deps/d.data': b'D', 'source/s.data': b'S'}
        manifest = {folder: {} for folder in ('source', 'deps', 'binary')}
        for name, data in self.data.items():
            folder, relative = name.split('/', 1)
            manifest[folder][relative] = hashlib.sha256(data).hexdigest()
        self.manifest = json.dumps(manifest, sort_keys=True).encode()
        self.data['manifest.json'] = self.manifest

    def package(self):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as archive:
            for name in sorted(set(self.data) | {'source', 'deps', 'binary'}):
                data = self.data.get(name)
                member = tarfile.TarInfo(name)
                member.type = tarfile.DIRTYPE if data is None else tarfile.REGTYPE
                member.mode = 0o555 if data is None else 0o444
                member.size = 0 if data is None else len(data)
                archive.addfile(member, None if data is None else io.BytesIO(data))
        return output.getvalue()

    def validate(self, data=None, *, end=None):
        data = self.package() if data is None else data
        self.path.write_bytes(data)
        return validate_material_archive(self.path, self.manifest,
                                         execution_deadline=time.monotonic()+30 if end is None else end)

    def test_complete_canonical_data_archive_returns_exact_identity(self):
        data = self.package()
        identity = self.validate(data)
        self.assertEqual(identity.path, self.path.resolve())
        self.assertEqual(identity.sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(identity.size_bytes, len(data))
        self.assertEqual(identity.manifest_sha256, hashlib.sha256(self.manifest).hexdigest())
        with self.assertRaises(AttributeError):
            identity.size_bytes = 0

    def test_noncanonical_members_are_refused_before_content(self):
        for variant in ('absolute', 'parent', 'duplicate', 'symlink', 'hardlink', 'device',
                        'fifo', 'pax', 'pax_global', 'gnu_name', 'gnu_link', 'gnu_sparse',
                        'unknown', 'extra_directory', 'size', 'uid', 'gid', 'mode', 'mtime'):
            with self.subTest(variant=variant):
                member = tarfile.TarInfo('binary')
                member.type = tarfile.DIRTYPE
                member.mode = 0o555
                if variant == 'absolute': member.name = '/outside'
                elif variant == 'parent': member.name = '../outside'
                elif variant == 'duplicate': member.name = 'binary/b.data'
                elif variant == 'extra_directory': member.name = 'binary/empty'
                elif variant == 'size': member.size = 24*1024*1024+1
                elif variant in ('uid', 'gid', 'mtime'): setattr(member, variant, 1)
                elif variant == 'mode': member.mode = 0o777
                else:
                    member.type = {'symlink':tarfile.SYMTYPE,'hardlink':tarfile.LNKTYPE,
                                   'device':tarfile.CHRTYPE,'fifo':tarfile.FIFOTYPE,
                                   'pax':tarfile.XHDTYPE,'pax_global':tarfile.XGLTYPE,
                                   'gnu_name':tarfile.GNUTYPE_LONGNAME,'gnu_link':tarfile.GNUTYPE_LONGLINK,
                                   'gnu_sparse':tarfile.GNUTYPE_SPARSE,'unknown':b'Z'}[variant]
                data = member.tobuf(format=tarfile.USTAR_FORMAT) + self.package()[512:]
                with self.assertRaises(ValueError): self.validate(data)

    def test_file_hash_padding_and_footer_are_exact(self):
        original = self.package()
        for variant in ('sha', 'padding', 'truncated_header', 'truncated_data', 'truncated_tail',
                        'nonzero_tail', 'extra_zero_record', 'extra_nonzero_tail', 'checksum'):
            with self.subTest(variant=variant):
                data = bytearray(original)
                if variant == 'sha': data[1024] ^= 1  # first regular file body
                elif variant == 'padding': data[1025] = 1
                elif variant == 'truncated_header': data = data[:10]
                elif variant == 'truncated_data': data = data[:1024]
                elif variant == 'truncated_tail': data = data[:-1]
                elif variant == 'nonzero_tail': data[-1] = 1
                elif variant == 'extra_zero_record': data.extend(b'\0'*10240)
                elif variant == 'extra_nonzero_tail': data.extend(b'foreign')
                else: data[0] ^= 1
                with self.assertRaises(ValueError): self.validate(data)

    def test_manifest_paths_duplicates_and_member_count_are_bounded(self):
        for variant in ('escape', 'alias', 'file_directory_collision', 'duplicate_key', 'count'):
            with self.subTest(variant=variant):
                value = {'source': {}, 'deps': {}, 'binary': {}}
                identity = hashlib.sha256(b'x').hexdigest()
                if variant == 'escape': value['source']['../escape'] = identity
                elif variant == 'alias': value['source'] = {'a':identity,'A':identity}
                elif variant == 'file_directory_collision': value['source'] = {'a':identity,'a/b':identity}
                elif variant == 'count': value['source'] = {str(n):identity for n in range(8189)}
                data = (b'{"source":{},"source":{},"deps":{},"binary":{}}' if variant == 'duplicate_key'
                        else json.dumps(value).encode())
                self.path.write_bytes(b'')
                with self.assertRaises(ValueError):
                    validate_material_archive(self.path, data, execution_deadline=time.monotonic()+30)

    def test_aggregate_payload_limit_rejects_sparse_data_without_extracting(self):
        # The archive is sparse; only 512B headers are written, not 168MiB of fixtures.
        chunk = b'\0' * (1024*1024)
        zero_sha = hashlib.sha256()
        for _ in range(24): zero_sha.update(chunk)
        manifest = {'source':{str(n):zero_sha.hexdigest() for n in range(7)},'deps':{},'binary':{}}
        raw = json.dumps(manifest,sort_keys=True).encode()
        files = {'manifest.json':raw, **{'source/'+str(n):None for n in range(7)}}
        with self.path.open('wb') as stream:
            for name in sorted(set(files)|{'source','deps','binary'}):
                directory = name in {'source','deps','binary'}
                member = tarfile.TarInfo(name)
                member.type = tarfile.DIRTYPE if directory else tarfile.REGTYPE
                member.mode = 0o555 if directory else 0o444
                member.size = 0 if directory else (len(raw) if name=='manifest.json' else 24*1024*1024)
                stream.write(member.tobuf(format=tarfile.USTAR_FORMAT))
                if name=='manifest.json': stream.write(raw)
                elif not directory: stream.seek(member.size,os.SEEK_CUR)
                stream.write(b'\0'*((-member.size)%512))
            stream.write(b'\0'*1024)
            stream.write(b'\0'*((-stream.tell())%10240))
        with self.assertRaisesRegex(ValueError,'material_archive_total'):
            validate_material_archive(self.path,raw,execution_deadline=time.monotonic()+30)

    def test_expired_or_invalid_deadline_is_refused(self):
        for end in (time.monotonic()-1, float('nan'), float('inf'), True):
            with self.subTest(end=end):
                with self.assertRaises(ValueError): self.validate(end=end)

    def test_fixed_builder_refuses_foreign_material_before_destination_write(self):
        from agent.evaluation.native_xarray4493.archive import build_material_archive
        root = Path(self.temporary.name) / 'foreign'
        root.mkdir()
        for folder in ('source','deps','binary'): (root/folder).mkdir()
        (root/'manifest.json').write_bytes(self.manifest)
        with self.assertRaisesRegex(ValueError,'fixed_material_manifest_identity'):
            build_material_archive(root,self.path,execution_deadline=time.monotonic()+30)
        self.assertFalse(self.path.exists())

    def test_builder_deadline_and_aliased_source_overlap_refuse_before_writes(self):
        from agent.evaluation.native_xarray4493.archive import build_material_archive
        base = Path(self.temporary.name)
        root = base/'workspace'
        root.mkdir()
        (base/'alias').mkdir()
        aliased_root = base/'alias'/'..'/'workspace'
        destination = root/'materials.tar'
        with self.assertRaisesRegex(ValueError,'fresh_disjoint_material_archive_required'):
            build_material_archive(aliased_root,destination,execution_deadline=time.monotonic()+30)
        for end in (time.monotonic()-1,float('nan'),True):
            with self.subTest(end=end):
                with self.assertRaises(ValueError):
                    build_material_archive(root,self.path,execution_deadline=end)
        self.assertFalse(destination.exists())
        self.assertFalse(self.path.exists())
        self.assertEqual(list(root.iterdir()),[])

    def test_regular_file_size_and_archive_link_are_refused(self):
        member = tarfile.TarInfo('binary/b.data')
        member.mode = 0o444
        member.size = 24*1024*1024+1
        data = self.package()
        with self.assertRaises(ValueError):
            self.validate(data[:512]+member.tobuf(format=tarfile.USTAR_FORMAT)+data[1024:])
        self.path.write_bytes(data)
        alias = Path(self.temporary.name)/'linked.tar'
        os.link(self.path,alias)
        with self.assertRaisesRegex(ValueError,'material_archive_file'):
            validate_material_archive(self.path,self.manifest,execution_deadline=time.monotonic()+30)


if __name__ == '__main__':
    unittest.main()
