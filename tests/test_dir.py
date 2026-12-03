"""Recursive directory CLI tests, including an optional real-image test."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from a3driverdoctor import a3dmd as m


def entry(path, directory=False, blocks=1, size=512):
    return SimpleNamespace(full_path=path, is_directory=directory,
                           blocks_used=blocks, size=size)


class DirectoryTests(unittest.TestCase):
    def cli(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = m.main(['dir', *map(str, args)])
        return status, out.getvalue(), err.getvalue()

    def listing(self, entries):
        image = MagicMock()
        image.get_volume_name.return_value = 'TEST'
        with patch.object(m, 'open_image') as opened, \
                patch.object(m, 'source_driver') as source, \
                patch.object(m, 'directory_entries', return_value=[
                    (entry.full_path, entry) for entry in entries]) as walk:
            opened.return_value.__enter__.return_value = image
            result = self.cli('--inputimage', 'test.po')
            opened.assert_called_once_with('test.po')
            opened.return_value.__exit__.assert_called_once()
            walk.assert_called_once_with(image)
            image.read_file.assert_not_called()
            image.write_file.assert_not_called()
            source.assert_not_called()
        return result

    def test_inputimage_required(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as caught:
            m.argument_parser().parse_args(['dir'])
        self.assertEqual(caught.exception.code, 2)

    def test_unrelated_options_rejected(self):
        for extra in (['--bundlefile', 'SOS.DRIVER'], ['--driver', '.TEST'],
                      ['--inputfile', 'SUBDIR'], ['--hash-mode', 'immutable'],
                      ['--dry-run'], ['--no-backup'], ['--force']):
            with self.subTest(extra=extra), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    m.argument_parser().parse_args(['dir', '--inputimage', 'x.po', *extra])
                self.assertEqual(caught.exception.code, 2)

    def test_no_abbreviated_or_short_options(self):
        for option in ('--input', '-i'):
            with self.subTest(option=option), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    m.argument_parser().parse_args(['dir', option, 'x.po'])
                self.assertEqual(caught.exception.code, 2)

    def test_help(self):
        out = StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            m.argument_parser().parse_args(['dir', '--help'])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn('--inputimage', out.getvalue())
        self.assertNotIn('--driver', out.getvalue())

    def test_recursive_paths_counts_and_columns(self):
        entries = [entry('/B/SAME'), entry('/A/DEEP/SAME', size=123),
                   entry('/EMPTY', True), entry('/B', True),
                   entry('/A/DEEP', True), entry('/A', True)]
        status, out, err = self.listing(entries)
        self.assertEqual((status, err), (0, ''))
        lines = out.splitlines()
        self.assertEqual(lines[0], 'Volume: TEST')
        self.assertEqual(lines[1].split(), ['PATH', 'KIND', 'BLOCKS', 'BYTES'])
        self.assertEqual([line.split()[0] for line in lines[2:-1]],
                         ['/A', '/A/DEEP', '/A/DEEP/SAME', '/B', '/B/SAME', '/EMPTY'])
        self.assertEqual(lines[4].split(), ['/A/DEEP/SAME', 'FILE', '1', '123'])
        self.assertEqual(lines[2].split(), ['/A', 'DIR', '1', '-'])
        self.assertEqual(lines[-1], '2 files; 4 directories')

    def test_case_insensitive_sort_with_deterministic_ties(self):
        status, out, err = self.listing([entry('/b'), entry('/a'), entry('/A')])
        self.assertEqual([line.split()[0] for line in out.splitlines()[2:-1]],
                         ['/A', '/a', '/b'])

    def test_empty_directory(self):
        status, out, err = self.listing([])
        self.assertEqual((status, err), (0, ''))
        self.assertTrue(out.endswith('0 files; 0 directories\n'))

    def test_long_paths_are_not_truncated(self):
        path = '/LONG.DIRECTORY/NESTED/DEEP/FILE'
        status, out, err = self.listing([entry('/A'), entry(path)])
        lines = out.splitlines()
        self.assertIn(path, lines[3])
        self.assertEqual(lines[2].index('FILE'), lines[1].index('KIND'))
        self.assertEqual(lines[3].index('FILE', len(path)), lines[1].index('KIND'))

    def test_image_open_failure(self):
        with patch.object(m, 'open_image', side_effect=m.DoctorError('bad image')):
            status, out, err = self.cli('--inputimage', 'bad.po')
        self.assertEqual((status, out), (1, ''))
        self.assertIn('bad image', err)
        self.assertNotIn('Traceback', err)

    def test_traversal_failure_closes_image(self):
        with patch.object(m, 'open_image') as opened, \
                patch.object(m, 'directory_entries', side_effect=ValueError('bad directory')):
            status, out, err = self.cli('--inputimage', 'bad.po')
            opened.return_value.__exit__.assert_called_once()
        self.assertEqual((status, out), (1, ''))
        self.assertIn('bad directory', err)

    def test_missing_image(self):
        with tempfile.TemporaryDirectory() as directory:
            status, out, err = self.cli('--inputimage', Path(directory) / 'missing.po')
        self.assertEqual((status, out), (1, ''))
        self.assertIn('Image does not exist', err)

    def test_walker_includes_empty_directories_and_nested_files(self):
        root = MagicMock()
        root.parse.return_value = [SimpleNamespace(filename='A', is_directory=True, key_block=7)]
        nested = MagicMock()
        nested.parse.return_value = [SimpleNamespace(filename='FILE', is_directory=False)]
        fake = SimpleNamespace(parse_prodos_directory=MagicMock(return_value=root),
                               ProDOSSubdirectory=MagicMock(return_value=nested))
        image = object()
        with patch.dict(sys.modules, {'diskii': fake}):
            rows = list(m.directory_entries(image))
        self.assertEqual([path for path, entry in rows], ['A', 'A/FILE'])
        fake.ProDOSSubdirectory.assert_called_once_with(image, 7, 'A')
        nested.parse.return_value = []
        with patch.dict(sys.modules, {'diskii': fake}):
            self.assertEqual([path for path, entry in m.directory_entries(image)], ['A'])

    def test_walker_rejects_repeated_directory_block(self):
        root = MagicMock()
        root.parse.return_value = [SimpleNamespace(filename='LOOP', is_directory=True, key_block=2)]
        fake = SimpleNamespace(parse_prodos_directory=MagicMock(return_value=root),
                               ProDOSSubdirectory=MagicMock())
        with patch.dict(sys.modules, {'diskii': fake}):
            with self.assertRaisesRegex(m.DoctorError, 'referenced more than once'):
                list(m.directory_entries(object()))
        fake.ProDOSSubdirectory.assert_not_called()

    def test_walker_propagates_subdirectory_errors(self):
        root = MagicMock()
        root.parse.return_value = [SimpleNamespace(filename='BAD', is_directory=True, key_block=7)]
        nested = MagicMock()
        nested.parse.side_effect = ValueError('corrupt subdirectory')
        fake = SimpleNamespace(parse_prodos_directory=MagicMock(return_value=root),
                               ProDOSSubdirectory=MagicMock(return_value=nested))
        with patch.dict(sys.modules, {'diskii': fake}):
            with self.assertRaisesRegex(ValueError, 'corrupt subdirectory'):
                list(m.directory_entries(object()))

    def test_real_nested_image_is_read_only(self):
        try:
            diskii = m.load_diskii()
        except m.DoctorError as exc:
            self.skipTest(str(exc))
        from diskii.disk_creator import create_blank_prodos_image
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'nested.po'
            create_blank_prodos_image(path, volume_name='TEST')
            with diskii.open_disk_image(path, read_only=False) as image:
                image.create_directory('A')
                image.create_directory('A/DEEP')
                image.create_directory('EMPTY')
                image.create_file('SAME', 0x06, b'root')
                image.create_file('A/DEEP/SAME', 0x06, b'nested')
            before = path.read_bytes()
            children = sorted(p.name for p in Path(directory).iterdir())
            with patch.object(diskii, 'open_disk_image', wraps=diskii.open_disk_image) as opened:
                status, out, err = self.cli('--inputimage', path)
                opened.assert_called_once_with(path, read_only=True)
            self.assertEqual((status, err), (0, ''))
            self.assertIn('A/DEEP/SAME', out)
            self.assertIn('EMPTY', out)
            self.assertIn('2 files; 3 directories', out)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(sorted(p.name for p in Path(directory).iterdir()), children)


if __name__ == '__main__':
    unittest.main()
