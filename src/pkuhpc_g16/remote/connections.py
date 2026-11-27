"""Connection lifecycle: caching, one dialog per endpoint, role routing."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable

from ..domain.errors import HostKeyUnknown
from ..domain.models import ClusterConfig, NodeRole, utcnow
from ..settings import AppSettings
from .asyncssh_transport import AsyncSSHTransportFactory, HostKeyPolicy
from .auth import AuthBroker
from .transport import ConnectionInfo, Transport
from .virtual import VirtualTransportFactory, virtual_cluster

HostKeyPrompt = Callable[[str, str], Awaitable[bool]]


@dataclass
class ConnectionKey:
    cluster_id: str
    host: str
    username: str
    port: int = 22
    role: NodeRole = NodeRole.LOGIN

    @property
    def cache_key(self) -> tuple[str, str, int, str]:
        return (self.cluster_id, self.host, self.port, self.username)


class ConnectionManager:
    def __init__(
        self,
        settings: AppSettings,
        broker: AuthBroker,
        *,
        host_key_prompt: HostKeyPrompt | None = None,
        virtual_factory: VirtualTransportFactory | None = None,
    ):
        self.settings = settings
        self.broker = broker
        self.policy = HostKeyPolicy(trusted=dict(settings.trusted_fingerprints))
        self.host_key_prompt = host_key_prompt
        self._virtual_factory = virtual_factory or VirtualTransportFactory(virtual_cluster("virtual"), broker)
        self._real_factory = AsyncSSHTransportFactory(broker, self.policy)
        self._transports: dict[tuple[str, str, int, str], Transport] = {}
        self._locks: dict[tuple[str, str, int, str], asyncio.Lock] = {}
        self._status: dict[tuple[str, str, int, str], ConnectionInfo] = {}
        self._last_error: dict[tuple[str, str, int, str], str] = {}

    # -- routing ----------------------------------------------------------
    def use_virtual(self, cluster_id: str) -> bool:
        return cluster_id == "virtual" or self.settings.virtual_mode

    def _factory(self, cluster_id: str):
        return self._virtual_factory if self.use_virtual(cluster_id) else self._real_factory

    def _key(self, cluster: ClusterConfig, role: NodeRole, username: str, port: int) -> ConnectionKey:
        node = cluster.node(role)
        if node is None:
            node = cluster.login
        return ConnectionKey(cluster.id, node.host, username, node.port or port, role)

    # -- public API -------------------------------------------------------
    async def get(self, cluster_id: str, role: NodeRole, username: str, purpose: str = "") -> Transport:
        cluster = self.settings.cluster(cluster_id)
        node = cluster.node(role) or cluster.login
        key = self._key(cluster, role, username, node.port)
        lock = self._locks.setdefault(key.cache_key, asyncio.Lock())
        async with lock:
            existing = self._transports.get(key.cache_key)
            if existing is not None and not existing.closed:
                return existing
            if existing is not None:
                await existing.close()
                self._transports.pop(key.cache_key, None)
            try:
                transport = await self._connect_with_trust(cluster, key, purpose)
            except HostKeyUnknown as exc:
                accepted = False
                if self.host_key_prompt is not None:
                    accepted = await self.host_key_prompt(exc.object, exc.fingerprint)
                if not accepted:
                    raise
                self.trust_host(exc.object, exc.fingerprint)
                transport = await self._connect_with_trust(cluster, key, purpose)
            except Exception as exc:  # noqa: BLE001 - keep status for the UI
                self._last_error[key.cache_key] = str(exc)
                self._status[key.cache_key] = ConnectionInfo(
                    cluster_id=cluster_id,
                    host=key.host,
                    username=username,
                    role=role,
                    connected_at="",
                    detail=str(exc),
                )
                raise
            self._transports[key.cache_key] = transport
            self._status[key.cache_key] = ConnectionInfo(
                cluster_id=cluster_id,
                host=key.host,
                username=username,
                role=role,
                fingerprint=self.policy.trusted.get(key.host, ""),
                transport=transport,
                connected_at=utcnow(),
            )
            self._last_error.pop(key.cache_key, None)
            return transport

    async def _connect_with_trust(self, cluster: ClusterConfig, key: ConnectionKey, purpose: str) -> Transport:
        factory = self._factory(cluster.id)
        if isinstance(factory, VirtualTransportFactory):
            transport = await factory.connect(cluster.id, key.host, key.username, key.role, purpose, port=key.port)
            return transport
        self._real_factory.policy.trusted = dict(self.settings.trusted_fingerprints) or self.policy.trusted
        node = cluster.node(key.role) or cluster.login
        return await factory.connect(cluster.id, node.host, key.username, key.role, purpose, port=key.port)

    async def get_login(self, cluster_id: str, username: str, purpose: str = "") -> Transport:
        return await self.get(cluster_id, NodeRole.LOGIN, username, purpose)

    async def get_data(self, cluster_id: str, username: str, purpose: str = "") -> Transport:
        """Backward-compatible alias; the workbench now uses one login connection."""
        return await self.get_login(cluster_id, username, purpose)

    def trust_host(self, host: str, fingerprint: str) -> None:
        self.settings.trusted_fingerprints[host] = fingerprint
        self.policy.remember(host, fingerprint)
        self.settings.save()

    def status(self, cluster_id: str | None = None) -> list[ConnectionInfo]:
        entries = list(self._status.values())
        if cluster_id:
            entries = [e for e in entries if e.cluster_id == cluster_id]
        return entries

    def is_connected(self, cluster_id: str) -> bool:
        for key, transport in self._transports.items():
            if key[0] == cluster_id and not transport.closed:
                return True
        return False

    def endpoint_state(self, cluster_id: str, role: NodeRole) -> str:
        cluster = self.settings.cluster(cluster_id)
        node = cluster.node(role) or cluster.login
        for key, transport in self._transports.items():
            if key[0] == cluster_id and key[1] == node.host and not transport.closed:
                return "已连接"
        if not self.settings.cluster(cluster_id).verified and not self.use_virtual(cluster_id):
            return "待联调"
        return "未连接"

    async def close(self, cluster_id: str, role: NodeRole | None = None) -> None:
        for key, transport in list(self._transports.items()):
            if key[0] != cluster_id:
                continue
            if role is not None:
                cluster = self.settings.cluster(cluster_id)
                node = cluster.node(role) or cluster.login
                if key[1] != node.host:
                    continue
            await transport.close()
            self._transports.pop(key, None)
            self._status.pop(key, None)

    async def close_all(self) -> None:
        for transport in list(self._transports.values()):
            try:
                await transport.close()
            except Exception:  # noqa: BLE001
                pass
        self._transports.clear()
        self._status.clear()

    def active_transports(self) -> list[Transport]:
        return [t for t in self._transports.values() if not t.closed]
