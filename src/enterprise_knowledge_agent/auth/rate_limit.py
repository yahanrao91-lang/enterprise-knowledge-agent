"""进程内登录失败限流。

仅适用于本地单实例演示；多进程/多实例生产环境应改用 Redis 等共享存储。
"""

import threading
import time
from collections import deque


class LoginRateLimiter:
    def __init__(
        self,
        *,
        max_attempts: int = 5,
        window_seconds: int = 300,
        lock_seconds: int = 300,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.lock_seconds = lock_seconds
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def retry_after(self, key: str) -> int | None:
        """返回仍需等待的秒数；未锁定则返回 None。"""
        now = time.monotonic()
        with self._lock:
            locked_until = self._locked_until.get(key)
            if locked_until is None:
                return None
            if locked_until <= now:
                self._locked_until.pop(key, None)
                self._failures.pop(key, None)
                return None
            return max(1, int(locked_until - now + 0.999))

    def record_failure(self, key: str) -> int | None:
        """记录失败；达到阈值时锁定并返回等待秒数。"""
        now = time.monotonic()
        with self._lock:
            attempts = self._failures.setdefault(key, deque())
            while attempts and attempts[0] <= now - self.window_seconds:
                attempts.popleft()
            attempts.append(now)
            if len(attempts) >= self.max_attempts:
                self._locked_until[key] = now + self.lock_seconds
                return self.lock_seconds
        return None

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()
            self._locked_until.clear()
