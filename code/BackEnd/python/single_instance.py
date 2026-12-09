"""One Contacts application per desktop session, with an activation request.

Windows uses kernel objects which are automatically released on process exit.
The POSIX implementation supports running and testing the source on Linux.
Neither implementation stores contact data or opens a network listener.
"""
import os


class WindowsInstance:
    NAME = r'Local\DaniTechRepairs.OutlookContactList.Instance.v1'
    READY = 0
    ABANDONED = 0x80
    TIMEOUT = 0x102

    def __init__(self, name=None, api=None):
        import ctypes
        from ctypes import wintypes
        if api is None:
            api = ctypes.WinDLL('kernel32', use_last_error=True)
            for func, args, result in (
                ('CreateEventW', (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR), wintypes.HANDLE),
                ('CreateMutexW', (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR), wintypes.HANDLE),
                ('WaitForSingleObject', (wintypes.HANDLE, wintypes.DWORD), wintypes.DWORD),
                ('SetEvent', (wintypes.HANDLE,), wintypes.BOOL),
                ('ReleaseMutex', (wintypes.HANDLE,), wintypes.BOOL),
                ('CloseHandle', (wintypes.HANDLE,), wintypes.BOOL),
            ):
                function = getattr(api, func)
                function.argtypes = args
                function.restype = result
        self.api = api
        self.event = self.mutex = None
        self.primary = False
        name = name or self.NAME
        try:
            # Create the event first so even a launch during initial UI startup
            # can deliver a request. Auto-reset coalesces rapid duplicate launches.
            self.event = api.CreateEventW(None, False, False, name + '.Activate')
            if not self.event:
                self._fail('create activation event')
            self.mutex = api.CreateMutexW(None, False, name + '.Mutex')
            if not self.mutex:
                self._fail('create instance mutex')
            result = api.WaitForSingleObject(self.mutex, 0)
            if result in (self.READY, self.ABANDONED):
                self.primary = True
            elif result == self.TIMEOUT:
                if not api.SetEvent(self.event):
                    self._fail('signal existing instance')
            else:
                self._fail('acquire instance mutex')
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _fail(action):
        import ctypes
        code = getattr(ctypes, 'get_last_error', lambda: 0)()
        raise OSError(f'Unable to {action} (Windows error {code}).')

    def activation_pending(self):
        if not self.primary or not self.event:
            return False
        result = self.api.WaitForSingleObject(self.event, 0)
        if result == self.READY:
            return True
        if result == self.TIMEOUT:
            return False
        self._fail('read activation event')

    def close(self):
        if self.mutex:
            if self.primary:
                self.api.ReleaseMutex(self.mutex)
            self.api.CloseHandle(self.mutex)
            self.mutex = None
        if self.event:
            self.api.CloseHandle(self.event)
            self.event = None
        self.primary = False


class PosixInstance:
    def __init__(self, path):
        import fcntl
        path.parent.mkdir(parents=True, exist_ok=True)
        # Never unlink the lock file: other processes may already hold an open
        # descriptor. The OS releases the advisory lock even on abnormal exit.
        self.fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_APPEND, 0o600)
        self.primary = False
        try:
            self.seen = os.fstat(self.fd).st_size
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.primary = True
            except BlockingIOError:
                # An append is atomic; multiple requests can be coalesced.
                os.write(self.fd, b'1')
        except BaseException:
            self.close()
            raise

    def activation_pending(self):
        if not self.primary or self.fd is None:
            return False
        size = os.fstat(self.fd).st_size
        changed = size != self.seen
        self.seen = size
        return changed

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        self.primary = False


def acquire_instance():
    if os.name == 'nt':
        return WindowsInstance()
    from app_paths import FAVORITES_DIR
    return PosixInstance(FAVORITES_DIR / 'application-instance.lock')
