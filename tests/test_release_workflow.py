"""T10: oba zdarzenia wymagają tej samej bramki przed publikacją."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class ReleaseWorkflowTest(unittest.TestCase):
    def workflow(self, name):
        return yaml.load((ROOT / '.github/workflows' / name).read_text(), Loader=yaml.BaseLoader)

    def test_tag_and_manual_share_a_required_qa_package_gate_before_publication(self):
        workflow = self.workflow('release-geotiff.yml')
        self.assertEqual(set(workflow['on']), {'push', 'workflow_dispatch'})
        steps = workflow['jobs']['release']['steps']
        gate = next(i for i, s in enumerate(steps) if './scripts/build package ' in s.get('run', ''))
        publish = next(i for i, s in enumerate(steps) if s.get('uses', '').startswith('softprops/action-gh-release@'))
        self.assertLess(gate, publish)
        self.assertNotIn('if', steps[gate])
        self.assertNotIn('continue-on-error', steps[gate])
        self.assertIn('--run-dir /build/geotiff/current', steps[gate]['run'])
        self.assertIn('manual', steps[gate]['env']['RELEASE_MODE'])
        self.assertIn('tag', steps[gate]['env']['RELEASE_MODE'])
        self.assertEqual(steps[publish]['with']['fail_on_unmatched_files'], 'true')
        self.assertIn('--wgs84', steps[gate]['run'])
        self.assertEqual(steps[gate]['id'], 'package')
        self.assertEqual(steps[publish]['with']['files'], '${{ steps.package.outputs.files }}')
        self.assertFalse(any('data/caves/*' in s.get('run', '') for s in steps))

    def test_package_selection_for_current_and_legacy_tags(self):
        steps = self.workflow('release-geotiff.yml')['jobs']['release']['steps']
        gate = next(step for step in steps if './scripts/build package ' in step.get('run', ''))
        base = 'build/geotiff-tatry-v0.8.0'
        for mode, supported in [('manual', False), ('manual', True), ('tag', True)]:
            with self.subTest(mode=mode, supported=supported), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                script = root / 'scripts/build'
                script.parent.mkdir()
                script.write_text(r"""#!/bin/sh
set -eu
test "$1" = package
if [ "$2" = --help ]; then
    echo "usage: package --mode $OPTION"
    exit 0
fi
printf '%s\n' "$@" > arguments
if [ -z "$OPTION" ]; then
    for arg do [ "$arg" != --wgs84 ] || exit 2; done
fi
""")
                # Kontener montuje /tmp z noexec.
                command = gate['run'].replace('./scripts/build ', 'sh ./scripts/build ')
                output = root / 'output'
                env = dict(os.environ, RELEASE_TAG='v0.8.0', RELEASE_MODE=mode,
                           GITHUB_OUTPUT=str(output), OPTION='--wgs84' if supported else '')
                subprocess.run(['bash', '-eu', '-c', command], cwd=root, env=env, check=True)
                args = (root / 'arguments').read_text().splitlines()
                self.assertEqual(args[args.index('--mode') + 1], mode)
                self.assertEqual('--wgs84' in args, supported)
                files = [base + '.zip']
                if supported:
                    files.append(base + '-wgs84.zip')
                self.assertEqual(output.read_text().splitlines(), ['files<<EOF', *files, 'EOF'])
                if mode == 'manual' and supported:
                    output.unlink()
                    script.write_text(script.read_text() + 'exit 1\n')
                    failed = subprocess.run(['bash', '-eu', '-c', command], cwd=root, env=env)
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertFalse(output.exists())

    def test_legacy_tag_without_build_wrapper_stops_before_generation(self):
        workflow = self.workflow('release-geotiff.yml')
        self.assertIn('v0.8.0', workflow['on']['workflow_dispatch']['inputs']['tag']['description'])
        steps = workflow['jobs']['release']['steps']
        check = next(s for s in steps if 'git check-ref-format' in s.get('run', ''))
        generate = next(s for s in steps if './scripts/build generate' in s.get('run', ''))
        self.assertLess(steps.index(check), steps.index(generate))
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(['bash', '-e', '-c', 'git() { :; }\n' + check['run']],
                cwd=tmp, env=dict(os.environ, RELEASE_TAG='v0.6.2'), capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('scripts/build', result.stderr)

    def test_retry_cannot_mix_release_assets_from_different_runs(self):
        workflow = self.workflow('release-geotiff.yml')
        job = workflow['jobs']['release']
        self.assertIn('inputs.tag || github.ref_name', job['concurrency']['group'])
        steps = job['steps']
        publish = next(i for i, s in enumerate(steps) if s.get('uses', '').startswith('softprops/'))
        guard = steps[publish - 1]
        self.assertNotIn('continue-on-error', guard)
        self.assertNotIn('if', guard)
        self.assertEqual(guard['env']['FILES'], steps[publish]['with']['files'])
        self.assertEqual(guard['shell'], 'bash')
        self.assertIn('--paginate', guard['run'])
        self.assertIn('--slurp', guard['run'])
        names = ['geotiff-tatry-v1.zip', 'geotiff-tatry-v1-wgs84.zip']
        command = 'gh() { printf "%s\\n" "$PAGES"; return "$STATUS"; }\n' + guard['run']
        for existing, draft, status, count, ok in [
                ([], True, 0, 2, True), (['other.txt'], True, 0, 2, True),
                (names[:1], True, 0, 2, False), (names[1:], True, 0, 2, False),
                (names[:1], False, 0, 2, False), (names, False, 0, 2, False),
                ([], True, 1, 2, False), (names[:1], False, 0, 1, True)]:
            with self.subTest(existing=existing, draft=draft, status=status, count=count):
                pages = [[{'tag_name': 'v2', 'assets': [{'name': names[0]}]}],
                         [{'tag_name': 'v1', 'draft': draft, 'assets': [{'name': n} for n in existing]}]]
                env = dict(os.environ, GITHUB_REPOSITORY='owner/repo', RELEASE_TAG='v1',
                           PAGES=json.dumps(pages), STATUS=str(status),
                           FILES='\n'.join('build/' + n for n in names[:count]))
                result = subprocess.run(['bash', '-eo', 'pipefail', '-c', command],
                                        env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, ok, result.stderr)

    def test_generation_has_full_history_read_permissions_and_no_bot_push(self):
        workflow = self.workflow('generate-geotiff.yml')
        self.assertEqual(set(workflow['on']), {'push', 'pull_request', 'workflow_dispatch'})
        self.assertNotIn('paths', workflow['on']['push'])
        self.assertEqual(workflow['permissions'], {'contents': 'read'})
        job = workflow['jobs']['generate']
        self.assertNotIn('if', job)
        self.assertNotIn('permissions', job)
        checkout = next(s for s in job['steps'] if s.get('uses', '').startswith('actions/checkout@'))
        self.assertEqual(checkout['with']['fetch-depth'], '0')
        commands = '\n'.join(s.get('run', '') for s in job['steps'])
        for unsafe in ('git push', 'git commit', 'apt-get', 'pip install', 'HEAD~1'):
            self.assertNotIn(unsafe, commands)
        self.assertIn('./scripts/build generate --changed', commands)
        self.assertIn('--require-results', commands)

    def test_qa_archive_is_readable_by_another_user_without_changing_bytes(self):
        self.assertEqual(os.geteuid(), 0, 'Regresja wymaga przypiętego kontenera')
        steps = self.workflow('release-geotiff.yml')['jobs']['release']['steps']
        permission = next((i for i, step in enumerate(steps)
            if step.get('name') == 'Udostępnij odebraną paczkę do odczytu na runnerze'), None)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            root.chmod(0o755)
            (root / 'build').mkdir(mode=0o755)
            archive = root / 'build/geotiff-tatry-v1.2.3.zip'
            archive.write_bytes(bytes(range(256)) * 5)
            geographic = root / 'build/geotiff-tatry-v1.2.3-wgs84.zip'
            geographic.write_bytes(b'WGS84')
            geographic.chmod(0o600)
            archive.chmod(0o600)  # mkstemp w kontenerze root, odbiorca hostowy ma inne UID
            before = hashlib.sha256(archive.read_bytes()).hexdigest()

            def reader_identity():
                os.setgroups([])
                os.setgid(65534)
                os.setuid(65534)

            def read_as_publisher():
                return subprocess.run([sys.executable, '-c',
                    'from pathlib import Path; import sys; print(Path(sys.argv[1]).read_bytes().hex())',
                    str(archive)], capture_output=True, text=True, preexec_fn=reader_identity)

            denied = read_as_publisher()
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn('PermissionError', denied.stderr)
            self.assertIsNotNone(permission, 'Brak przekazania prawa odczytu ZIP po QA')
            gate = next(i for i, step in enumerate(steps) if './scripts/build package ' in step.get('run', ''))
            publish = next(i for i, step in enumerate(steps)
                if step.get('uses', '').startswith('softprops/action-gh-release@'))
            self.assertLess(gate, permission)
            self.assertLess(permission, publish)
            self.assertNotIn('if', steps[permission])
            self.assertNotIn('continue-on-error', steps[permission])
            # W teście już jesteśmy root; wykonujemy rzeczywisty chmod z workflow.
            self.assertEqual(steps[permission]['env']['FILES'], '${{ steps.package.outputs.files }}')
            environment = dict(os.environ, FILES=f'{archive}\n{geographic}')
            command = 'sudo() { "$@"; }\n' + steps[permission]['run']
            result = subprocess.run(['bash', '-eu', '-c', command],
                cwd=root, env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(geographic.stat().st_mode & 0o777, 0o644)
            received = read_as_publisher()
            self.assertEqual(received.returncode, 0, received.stderr)
            self.assertEqual(bytes.fromhex(received.stdout), archive.read_bytes())
            self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), before)
            self.assertEqual(archive.stat().st_mode & 0o777, 0o644)

    def test_publisher_never_overwrites_an_existing_release_asset(self):
        steps = self.workflow('release-geotiff.yml')['jobs']['release']['steps']
        publish = next(step for step in steps
            if step.get('uses', '').startswith('softprops/action-gh-release@'))
        self.assertEqual(publish['with'].get('overwrite_files'), 'false')


if __name__ == '__main__':
    unittest.main()
