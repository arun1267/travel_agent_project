"""Process-local tokens, rate counters, and conversation state."""

from threading import Lock
from time import monotonic


class LocalAuthStore:
    """Support one backend worker when Redis is unavailable in local development."""

    # Prepare storage and a lock for simultaneous requests.
    def __init__(self):
        self._values = {}
        self._lock = Lock()

    # Remove expired entries.
    def _prune(self, now):
        self._values = {key: row for key, row in self._values.items() if now < row[1]}

    # Store a value until it expires, optionally only when the key is new.
    def set(self, key, value, *, ex, nx=False):
        with self._lock:
            now = monotonic()
            self._prune(now)
            if nx and key in self._values:
                return False
            self._values[key] = (value, now + ex)
            return True

    def update(self, key, transform, *, ex, refresh_keys):
        with self._lock:
            now = monotonic()
            self._prune(now)
            expires = now + ex
            value = transform(self._values.get(key, (None, 0))[0])
            self._values[key] = (value, expires)
            for related_key in refresh_keys:
                if related_key in self._values:
                    self._values[related_key] = (self._values[related_key][0], expires)

    # Look up a value after clearing expired entries.
    def get(self, key):
        with self._lock:
            self._prune(monotonic())
            return self._values.get(key, (None, 0))[0]

    # Change when an existing entry expires.
    def expire(self, key, seconds):
        with self._lock:
            now = monotonic()
            self._prune(now)
            if key not in self._values:
                return False
            self._values[key] = (self._values[key][0], now + seconds)
            return True

    # Remove the entries for the given keys.
    def delete(self, *keys):
        with self._lock:
            for key in keys:
                self._values.pop(key, None)

    # Count attempts in the current time window and report the remaining time.
    def increment_rate(self, key, window):
        with self._lock:
            now = monotonic()
            self._prune(now)
            count, expires = self._values.get(key, (0, now + window))
            self._values[key] = (count + 1, expires)
            return count + 1, int(expires - now)
