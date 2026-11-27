"""A dedicated asyncio thread bridged to Qt signals."""

from __future__ import annotations

import asyncio
import threading
import traceback
import uuid
from concurrent.futures import CancelledError
from typing import Any, Awaitable, Callable

from PySide6.QtCore import QObject, Signal

from ..domain.errors import StoreClosedError


class AsyncBridge(QObject):
    call_done = Signal(str, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="pkuhpc-asyncio", daemon=True)
        self._thread.start()
        self._callbacks: dict[str, tuple[Callable | None, Callable | None]] = {}
        self._futures: dict[str, Any] = {}
        self.call_done.connect(self._dispatch)

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(
        self,
        coro: Awaitable[Any],
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
    ) -> str:
        call_id = uuid.uuid4().hex[:12]
        self._callbacks[call_id] = (on_done, on_error)
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        self._futures[call_id] = future
        future.add_done_callback(lambda f: self._finish(call_id, f))
        return call_id

    def cancel(self, call_id: str) -> None:
        future = self._futures.get(call_id)
        if future is not None and not future.done():
            future.cancel()

    def _finish(self, call_id: str, future) -> None:
        try:
            result = future.result()
            error = None
        except (asyncio.CancelledError, CancelledError):
            # Stopping a turn (or switching projects) is a normal event, not a crash.
            result = None
            error = asyncio.CancelledError()
        except BaseException as exc:  # noqa: BLE001 - delivered to the UI
            result = None
            error = exc
            traceback.print_exception(type(exc), exc, exc.__traceback__)
        self.call_done.emit(call_id, result, error)

    def _dispatch(self, call_id: str, result: Any, error: Any) -> None:
        self._futures.pop(call_id, None)
        on_done, on_error = self._callbacks.pop(call_id, (None, None))
        try:
            if error is not None:
                if on_error:
                    on_error(error)
            elif on_done:
                on_done(result)
        except StoreClosedError:
            # The callback belongs to a project that has since been closed (project switch
            # or shutdown).  Dropping it is correct: the widget it would update is gone.
            pass
        except RuntimeError as exc:
            # A queued callback can outlive its tab after a project switch; Qt then reports
            # a deleted C++ object instead of anything the user could act on.
            if "already deleted" not in str(exc):
                traceback.print_exc()
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
