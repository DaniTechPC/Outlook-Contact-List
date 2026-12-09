"""Test process exclusivity, activation delivery and cleanup; no live data."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from single_instance import PosixInstance, WindowsInstance


class InstanceTests(unittest.TestCase):
    def test_windows_primary_and_event(self):
        api = Mock()
        api.CreateEventW.return_value = 101
        api.CreateMutexW.return_value = 102
        api.WaitForSingleObject.side_effect = [0, 0x102, 0, 0x102]
        instance = WindowsInstance(api=api)
        self.assertTrue(instance.primary)
        self.assertFalse(instance.activation_pending())
        self.assertTrue(instance.activation_pending())
        self.assertFalse(instance.activation_pending())
        instance.close()
        instance.close()
        api.ReleaseMutex.assert_called_once_with(102)
        self.assertEqual(api.CloseHandle.call_count, 2)
        api.SetEvent.assert_not_called()

    def test_windows_secondary_only_signals(self):
        api = Mock()
        api.CreateEventW.return_value = 101
        api.CreateMutexW.return_value = 102
        api.WaitForSingleObject.return_value = 0x102
        instance = WindowsInstance(api=api)
        self.assertFalse(instance.primary)
        api.SetEvent.assert_called_once_with(101)
        instance.close()
        api.ReleaseMutex.assert_not_called()
        self.assertEqual(api.CloseHandle.call_count, 2)

    def test_windows_abandoned_mutex_recovery(self):
        api = Mock()
        api.CreateEventW.return_value = 101
        api.CreateMutexW.return_value = 102
        api.WaitForSingleObject.return_value = 0x80
        instance = WindowsInstance(api=api)
        self.assertTrue(instance.primary)
        instance.close()
        api.ReleaseMutex.assert_called_once_with(102)

    @unittest.skipIf(os.name == 'nt', 'POSIX subprocess test')
    def test_process_exclusivity_and_crash_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'instance.lock'
            source = ('from pathlib import Path; from single_instance import PosixInstance; '
                      'import sys,time; g=PosixInstance(Path(sys.argv[1])); '
                      'print(g.primary,flush=True); '
                      'time.sleep(60) if g.primary else g.close()')
            command = [sys.executable, '-c', source, str(path)]
            cwd = Path(__file__).parent
            owner = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(owner.stdout.readline().strip(), 'True')
                second = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=5)
                self.assertEqual(second.stdout.strip(), 'False')
                self.assertEqual(path.stat().st_size, 1)
            finally:
                owner.kill(); owner.wait(timeout=5); owner.stdout.close()
            guard = PosixInstance(path)
            try:
                self.assertTrue(guard.primary)
                self.assertFalse(guard.activation_pending())
                for _ in range(3):
                    second = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=5)
                    self.assertEqual(second.stdout.strip(), 'False')
                self.assertTrue(guard.activation_pending())
                self.assertFalse(guard.activation_pending())
            finally:
                guard.close()
            guard = PosixInstance(path)
            self.assertTrue(guard.primary)
            guard.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
