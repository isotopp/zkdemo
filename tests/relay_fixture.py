"""A controllable loopback relay for real ZooKeeper connection tests."""

import os
import selectors
import socket
import socketserver
import threading
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path


class Relay(socketserver.ThreadingTCPServer):
    """Route CLI connections for one ZooKeeper address through a local port."""

    daemon_threads = True

    def __init__(self, target: int) -> None:
        super().__init__(("127.0.0.1", 0), RelayConnection)
        self.target = target
        self.lock = threading.Lock()
        self.connected = threading.Event()
        self.enabled = True
        self.peers: set[socket.socket] = set()

    def disconnect(self) -> None:
        with self.lock:
            self.enabled = False
            self.connected.clear()
            for peer in self.peers:
                with suppress(OSError):
                    peer.shutdown(socket.SHUT_RDWR)
            self.peers.clear()

    def resume(self) -> None:
        with self.lock:
            self.enabled = True


class RelayConnection(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        try:
            self.forward()
        except OSError:
            # Intentional disconnects and normal client shutdown both break
            # pending relay reads/writes.
            pass

    def forward(self) -> None:
        client = self.request
        relay = self.server
        assert isinstance(client, socket.socket)
        assert isinstance(relay, Relay)
        with relay.lock:
            if not relay.enabled:
                return
            upstream = socket.create_connection(("127.0.0.1", relay.target), 2)
            relay.peers.add(client)
        try:
            with upstream, selectors.DefaultSelector() as selector:
                selector.register(client, selectors.EVENT_READ, upstream)
                selector.register(upstream, selectors.EVENT_READ, client)
                while events := selector.select():
                    for registered, _ in events:
                        source = registered.fileobj
                        assert isinstance(source, socket.socket)
                        data = source.recv(65536)
                        if not data:
                            return
                        destination = registered.data
                        assert isinstance(destination, socket.socket)
                        destination.sendall(data)
                        if destination is client:
                            with relay.lock:
                                if client in relay.peers:
                                    relay.connected.set()
        finally:
            with relay.lock:
                relay.peers.discard(client)


@contextmanager
def running_relay(upstream_port: int) -> Generator[Relay]:
    with Relay(upstream_port) as relay:
        worker = threading.Thread(
            target=relay.serve_forever, kwargs={"poll_interval": 0.02}
        )
        worker.start()
        try:
            yield relay
        finally:
            relay.disconnect()
            relay.shutdown()
            worker.join()


def routed_environment(directory: Path, relays: dict[int, Relay]) -> dict[str, str]:
    """Route the CLI's actual network connections through per-port relays.

    Kazoo still uses real sessions, znodes and watches on the upstream servers.
    The fixture's own Kazoo clients can keep using the real addresses directly.
    """
    redirected = {port: relay.server_address[1] for port, relay in relays.items()}
    (directory / "sitecustomize.py").write_text(
        "import socket\n"
        "_direct = socket.getaddrinfo\n"
        f"_relay_ports = {redirected!r}\n"
        "def getaddrinfo(host, port, *args, **kwargs):\n"
        "    if host == '127.0.0.1':\n"
        "        port = _relay_ports.get(port, port)\n"
        "    return _direct(host, port, *args, **kwargs)\n"
        "socket.getaddrinfo = getaddrinfo\n",
        encoding="utf-8",
    )
    return {
        "PYTHONPATH": os.pathsep.join(
            filter(None, (str(directory), os.getenv("PYTHONPATH")))
        )
    }
