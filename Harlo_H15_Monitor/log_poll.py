"""State for optional read-only firmware history retrieval; no miner controls."""
import json
import urllib.error
import http.client


def describe_error(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return f'HTTP {exc.code}: {exc.reason}'[:200]
    if isinstance(exc, json.JSONDecodeError):
        return f'Invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})'
    if isinstance(exc, urllib.error.URLError):
        return f'Connection error: {exc.reason}'[:200]
    if isinstance(exc, TimeoutError):
        return 'Log request timed out'
    if isinstance(exc, http.client.IncompleteRead):
        return f'Incomplete HTTP response ({len(exc.partial)} bytes received)'
    return f'{type(exc).__name__}: {exc}'[:200]


FIELDS = ['log_last_attempt', 'log_last_success', 'log_poll_error',
          'log_poll_failures', 'log_poll_total_failures', 'log_poll_total_successes',
          'log_buffer_lines']


class LogPoll:
    def __init__(self):
        self.next_attempt = 0
        self.last_attempt = self.last_success = self.error = None
        self.failures = self.total_failures = self.successes = 0
        self.data = None
        self.uptime = None

    def update(self, start, stamp, interval, uptime, retrieve):
        """Return only a freshly retrieved validated buffer for archiving."""
        if uptime is not None:
            if self.uptime is not None and uptime + 2 < self.uptime:
                self.data = None
                self.next_attempt = 0
            self.uptime = uptime
        if start < self.next_attempt:
            return None
        self.last_attempt = stamp
        try:
            data = retrieve()
            if not isinstance(data, dict) or not isinstance(data.get('logs'), list):
                raise ValueError('Expected a JSON object containing a logs array')
            if any(not isinstance(line, str) for line in data['logs']):
                raise ValueError('Log array contains non-text entries')
        except Exception as exc:
            self.error = describe_error(exc)
            self.failures += 1
            self.total_failures += 1
            # Retry on the next normal telemetry poll, with bounded backoff
            # for repeated failures. Never issue rapid consecutive requests.
            self.next_attempt = start + max(interval, min(60, 5 * 2**min(self.failures-1, 4)))
            return None
        self.data = data
        self.last_success = stamp
        self.error = None
        self.failures = 0
        self.successes += 1
        self.next_attempt = start + max(20, interval)
        return data

    def diagnostics_data(self):
        # Do not reuse cached readings after a known failed fetch.
        return self.data if not self.error else None

    def fields(self):
        status = ('Retrying' if self.error else 'Available' if self.successes else 'Not yet polled')
        return dict(log_archive_status=status, log_last_attempt=self.last_attempt,
                    log_last_success=self.last_success, log_poll_error=self.error,
                    log_poll_failures=self.failures, log_poll_total_failures=self.total_failures,
                    log_poll_total_successes=self.successes,
                    log_buffer_lines=len(self.data['logs']) if self.data is not None else None)
