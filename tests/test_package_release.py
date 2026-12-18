"""Ta sama bramka T09 dla tagu i ręcznego wydania; bez publikacji."""
import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from pyproj import CRS

import test_qa as qa_fixture


class PackageTest(qa_fixture._QaFixture):
    def setUp(self):
        super().setUp()
        self.meta_path.write_text(self.meta_path.read_text().replace(
            "  name: Plan syntetyczny", "  name: Plan syntetyczny\n  inventory_number: T.X-01.02"))
        self.assertIsNotNone(importlib.util.find_spec('package_release'), 'Brak wspólnej bramki publikacji T10')
        import package_release
        self.package = package_release.package_run
        self.output = self.data.parent / (self.data.name + '-results')
        self.addCleanup(lambda: __import__('shutil').rmtree(self.output, ignore_errors=True))
        self.run = qa_fixture.generator.process_output([self.cave_dir], self.output, self.data,
                                                       self.coordinates_path, self.registry_path)
        self.archive = self.output / 'package.zip'
        self.reports = self.output / 'qa'
        self.options = {'registry_path': self.registry_path, 'aggregates': {}, 'observations': [],
                        'exceptions': {'schema_version': 1, 'exceptions': [self.exception(self.report(), 'orientation.unknown')]}}

    def pack(self, **kwargs):
        return self.package(self.data, self.output / 'current', self.archive, self.reports,
                            qa_kwargs=self.options, **kwargs)

    def test_wgs84_is_separate_and_covers_the_entrance(self):
        self.pack(wgs84=True)
        with zipfile.ZipFile(self.archive) as original:
            plan = json.loads(original.read('manifest.json'))['plans'][0]
            self.assertEqual(plan['acceptance']['crs'], 'EPSG:2180')
        with zipfile.ZipFile(self.output / 'package-wgs84.zip') as archive:
            metadata = json.loads(archive.read('manifest.json'))
            self.assertEqual(metadata['source_archive_sha256'], hashlib.sha256(self.archive.read_bytes()).hexdigest())
            name = '001131_T.X-01.02_Plan_syntetyczny.tif'
            self.assertCountEqual(archive.namelist(), ['manifest.json', name])
            image = Path(archive.extract(name, self.output))
            self.assertEqual(metadata['files'][0]['sha256'], hashlib.sha256(image.read_bytes()).hexdigest())
        info = json.loads(subprocess.check_output(['gdalinfo', '-json', str(image)]))
        self.assertEqual(CRS.from_wkt(info['coordinateSystem']['wkt']).to_epsg(), 4326)
        west, dx, _, north, _, dy = info['geoTransform']
        lon, lat = (float(plan['measurement'][key]) for key in ('lon', 'lat'))
        self.assertAlmostEqual((lon - west) / dx, 2, delta=1)
        self.assertAlmostEqual((lat - north) / dy, 3, delta=1)

    def test_warp_failure_preserves_both_packages(self):
        geographic = self.output / 'package-wgs84.zip'
        self.archive.write_bytes(b'old')
        geographic.write_bytes(b'old geographic')
        with patch('wgs84.reproject', side_effect=ValueError('warp failed')):
            with self.assertRaisesRegex(ValueError, 'warp failed'):
                self.pack(wgs84=True)
        self.assertEqual(self.archive.read_bytes(), b'old')
        self.assertEqual(geographic.read_bytes(), b'old geographic')

    def test_second_replace_failure_restores_outputs(self):
        geographic = self.output / 'package-wgs84.zip'
        replace = os.replace

        def fail_on_source(src, dst):
            if dst == self.archive:
                self.assertTrue(zipfile.is_zipfile(geographic))
                raise OSError('source replace failed')
            return replace(src, dst)

        for existing in (False, True):
            with self.subTest(existing=existing):
                if existing:
                    self.archive.write_bytes(b'old')
                    geographic.write_bytes(b'old geographic')
                with patch('package_release.os.replace', side_effect=fail_on_source):
                    with self.assertRaisesRegex(OSError, 'source replace failed'):
                        self.pack(wgs84=True)
                self.assertFalse(list(self.output.glob('.package-*')))
                if existing:
                    self.assertEqual(self.archive.read_bytes(), b'old')
                    self.assertEqual(geographic.read_bytes(), b'old geographic')
                else:
                    self.assertFalse(self.archive.exists())
                    self.assertFalse(geographic.exists())

    def test_complete_package_has_exact_manifest_inventory_and_external_qa(self):
        self.pack()
        with zipfile.ZipFile(self.archive) as package:
            self.assertEqual(set(package.namelist()), {'manifest.json', 'metadane/001131/image.tfw',
                '001131_T.X-01.02_Plan_syntetyczny.tif', 'metadane/001131/computed.json'})
            self.assertEqual(len(package.namelist()), 4)
        report = json.loads((self.reports / 'qa.json').read_text())
        self.assertTrue(report['passed'])
        self.assertEqual(report['plans'][0]['output_status'], 'current')
        self.assertEqual({p.name for p in self.run.iterdir()}, {'manifest.json', '001131'})

    def test_missing_extra_duplicate_stale_corrupt_and_bad_manifest_block_both_modes(self):
        manifest_path = self.run / 'manifest.json'
        original = manifest_path.read_bytes()
        tif = self.run / '001131/image_georef.tif'
        original_tif = tif.read_bytes()
        for mode in ('tag', 'manual'):
            for fault in ('missing', 'extra', 'duplicate', 'stale', 'corrupt', 'manifest', 'duplicate_key'):
                with self.subTest(mode=mode, fault=fault):
                    if fault == 'missing':
                        tif.unlink()
                    elif fault == 'extra':
                        (self.run / 'extra.tif').write_bytes(original_tif)
                    elif fault == 'corrupt':
                        tif.write_bytes(b'broken')
                    elif fault == 'manifest':
                        manifest_path.write_text('[]')
                    elif fault == 'duplicate_key':
                        manifest_path.write_text(original.decode().replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1'))
                    else:
                        manifest = json.loads(original)
                        if fault == 'duplicate':
                            manifest['plans'].append(copy.deepcopy(manifest['plans'][0]))
                        else:
                            manifest['environment']['Python'] = 'stale'
                        manifest_path.write_text(json.dumps(manifest))
                    self.archive.write_bytes(b'previous correct package')
                    with self.assertRaises(ValueError):
                        self.pack(mode=mode)
                    self.assertEqual(self.archive.read_bytes(), b'previous correct package')
                    manifest_path.write_bytes(original)
                    tif.write_bytes(original_tif)
                    (self.run / 'extra.tif').unlink(missing_ok=True)

    def test_qa_new_problem_stale_exception_and_technical_exception_block(self):
        original = copy.deepcopy(self.options['exceptions'])
        for mode in ('tag', 'manual'):
            for fault in ('stale', 'new', 'technical'):
                with self.subTest(mode=mode, fault=fault):
                    self.options['exceptions'] = copy.deepcopy(original)
                    if fault == 'stale':
                        self.options['exceptions']['exceptions'][0]['basis_sha256'] = 'old basis'
                    elif fault == 'new':
                        self.options['exceptions']['exceptions'] = []
                    else:
                        self.options['exceptions']['exceptions'][0]['rule'] = 'result.corrupt'
                    with self.assertRaises(ValueError):
                        self.pack(mode=mode)
                    self.assertFalse(self.archive.exists())

    def test_missing_inventory_and_unsafe_presentation_names_block_both_modes_atomically(self):
        import yaml
        original = yaml.safe_load(self.meta_path.read_text())
        for field, value in (('inventory_number', None), ('inventory_number', 'X:stream'),
                             ('name', 'bad\\path'), ('name', "''")):
            metadata = copy.deepcopy(original)
            if value is None:
                del metadata['cave'][field]
            else:
                metadata['cave'][field] = value
            self.meta_path.write_text(yaml.safe_dump(metadata, allow_unicode=True))
            self.run = qa_fixture.generator.process_output([self.cave_dir], self.output,
                self.data, self.coordinates_path, self.registry_path)
            self.options['exceptions']['exceptions'] = [self.exception(self.report(), 'orientation.unknown')]
            current = (self.output / 'current').readlink()
            self.archive.write_bytes(b'previous correct package')
            for mode in ('tag', 'manual'):
                with self.subTest(field=field, value=value, mode=mode), self.assertRaisesRegex(ValueError, '001131.*' + field):
                    self.pack(mode=mode)
                self.assertEqual(self.archive.read_bytes(), b'previous correct package')
                self.assertEqual((self.output / 'current').readlink(), current)

    def test_current_is_resolved_once_and_reports_must_stay_outside_run(self):
        import package_release
        original = package_release.create_report
        def move_current(*args, **kwargs):
            self.assertEqual(kwargs['run_dir'], self.run)
            (self.output / 'current').unlink()
            (self.output / 'current').symlink_to('missing-run')
            return original(*args, **kwargs)
        with patch.object(package_release, 'create_report', side_effect=move_current):
            self.pack()
        self.assertTrue(self.archive.is_file())
        with self.assertRaises(ValueError):
            self.package(self.data, self.run, self.archive, self.run / 'qa', qa_kwargs=self.options)

    def test_package_and_reports_cannot_overwrite_common_input_registry(self):
        registry = self.output / 'protected-inputs/registry.json'
        registry.parent.mkdir()
        original = self.registry_path.read_bytes()
        registry.write_bytes(original)
        self.options['registry_path'] = registry
        with self.assertRaises(ValueError):
            self.package(self.data, self.run, registry, self.reports, qa_kwargs=self.options)
        self.assertEqual(registry.read_bytes(), original)
        with self.assertRaises(ValueError):
            self.package(self.data, self.run, self.archive, registry.parent, qa_kwargs=self.options)
        self.assertFalse((registry.parent / 'qa.json').exists())


if __name__ == '__main__':
    unittest.main()
