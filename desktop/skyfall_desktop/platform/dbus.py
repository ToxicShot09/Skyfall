"""Small helpers over jeepney, the D-Bus library."""

from __future__ import annotations

import itertools
import secrets
import threading
from collections.abc import Callable
from queue import Empty, Queue

from jeepney import DBusAddress, DBusErrorResponse, MatchRule, new_method_call
from jeepney.bus_messages import message_bus
from jeepney.io.common import RouterClosed
from jeepney.io.threading import DBusRouter, open_dbus_connection
from jeepney.wrappers import unwrap_msg

Variant = tuple[str, object]
# Everything that can go wrong with a call: refused, no answer in time, or the bus is gone.
FAILURES = (DBusErrorResponse, RouterClosed, TimeoutError, OSError)


class Bus:
    """One D-Bus connection that any thread may use."""

    def __init__(self, address: str = "SESSION", router=None):
        self.router = router or DBusRouter(open_dbus_connection(address, enable_fds=True))

    def call(self, name: str, path: str, interface: str, method: str, signature: str | None = None, *args, timeout: float = 5):
        """Call a method and return its results as a tuple."""
        message = new_method_call(DBusAddress(path, name, interface), method, signature, args)
        return unwrap_msg(self.router.send_and_get_reply(message, timeout=timeout))

    def get(self, name: str, path: str, interface: str, prop: str, timeout: float = 5):
        """A property's value."""
        return self.call(name, path, "org.freedesktop.DBus.Properties", "Get", "ss", interface, prop, timeout=timeout)[0][1]

    def subscribe(self, rule: MatchRule, queue: Queue):
        """Put matching signals in `queue`. Returns the handle that ends the subscription."""
        handle = self.router.filter(rule, queue=queue)
        handle.__enter__()
        self.router.send_and_get_reply(message_bus.AddMatch(rule), timeout=5)
        return handle

    def on_signal(self, rule: MatchRule, callback: Callable[[tuple], None]) -> None:
        """Call `callback(body)` for every matching signal, on a thread of its own."""
        queue: Queue = Queue()
        self.subscribe(rule, queue)

        def pump() -> None:
            while True:
                callback(queue.get().body)

        threading.Thread(target=pump, name=f"dbus {rule.header_fields.get('member', '')}", daemon=True).start()


PORTAL, PORTAL_PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"


class PortalDenied(Exception):
    """The user said no, or closed the dialog."""


class Portal:
    """Calls to the desktop portal, which asks the user and answers later with a signal."""

    def __init__(self, bus: Bus):
        self.bus = bus
        self._sender = bus.router.unique_name.lstrip(":").replace(".", "_")
        self._count = itertools.count(1)

    def token(self) -> str:
        return f"skyfall{next(self._count)}_{secrets.token_hex(4)}"

    def call(self, interface: str, method: str, signature: str | None = None, *args):
        return self.bus.call(PORTAL, PORTAL_PATH, f"org.freedesktop.portal.{interface}", method, signature, *args)

    def get(self, interface: str, prop: str):
        return self.bus.get(PORTAL, PORTAL_PATH, f"org.freedesktop.portal.{interface}", prop)

    def ask(self, interface: str, method: str, signature: str, *args, options: dict[str, Variant], timeout: float = 30) -> dict[str, Variant]:
        """Make a request and wait for its answer. `options` goes last, as in every portal method."""
        token = self.token()
        path = f"{PORTAL_PATH}/request/{self._sender}/{token}"
        answers: Queue = Queue()
        # Listen first: the answer can come before the call returns.
        rule = MatchRule(type="signal", interface="org.freedesktop.portal.Request", member="Response", path=path)
        handle = self.bus.subscribe(rule, answers)
        try:
            self.call(interface, method, signature, *args, options | {"handle_token": ("s", token)})
            code, results = answers.get(timeout=timeout).body
        except Empty:
            raise PortalDenied(f"{interface}.{method} was not answered") from None
        finally:
            handle.__exit__(None, None, None)
        if code != 0:
            raise PortalDenied(f"{interface}.{method} was declined" if code == 1 else f"{interface}.{method} failed")
        return results
