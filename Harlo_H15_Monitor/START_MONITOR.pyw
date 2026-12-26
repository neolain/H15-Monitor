"""Windowed entry point; also records otherwise invisible startup errors."""
import os
import sys
import traceback
from pathlib import Path


def main():
    log_path = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Harlo_H15_Monitor' / 'startup_errors.log'
    try:
        import monitor
        return monitor.run()
    except Exception:
        details = traceback.format_exc()
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open('a', encoding='utf-8') as log:
                from datetime import datetime
                log.write(f'\n{datetime.now().isoformat()}\n{details}\n')
            message = f'Unable to start Harlo H15 Monitor.\n\nSee {log_path} for details.\n\n{details.splitlines()[-1]}'
        except OSError:
            message = details
        try:
            if os.name == 'nt':
                import ctypes
                ctypes.windll.user32.MessageBoxW(None, message, 'Harlo H15 Monitor', 0x10)
            else:
                print(message, file=sys.stderr)
        except Exception:
            pass
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
