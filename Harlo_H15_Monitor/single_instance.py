"""Cross-process startup guard scoped to the monitor's shared data directory."""
import errno
import os
import sys

ALREADY_RUNNING = ('Harlo H15 Monitor is already running.\n\n'
                   'If you do not see the window, check your system tray '
                   '(including hidden icons).')

class InstanceLock:
    """An OS lock, not a PID or file-existence check. Never delete the lock file."""
    def __init__(self, path):
        self.path = path
        self.handle = None

    def acquire(self):
        if self.handle is not None:
            return True
        handle = open(self.path, 'a+b')
        try:
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or getattr(exc, 'winerror', None) == 33:
                return False
            raise
        except BaseException:
            handle.close()
            raise
        self.handle = handle
        return True

    def close(self):
        if self.handle is not None:
            # Closing the descriptor releases the kernel lock. A crash or
            # forced termination also releases it automatically.
            self.handle.close()
            self.handle = None


def notify_already_running():
    if os.name == 'nt':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, ALREADY_RUNNING, 'Harlo H15 Monitor', 0x00040040)
    else:
        print(ALREADY_RUNNING, file=sys.stderr)
