"""任务级本地透明 HTTP 记录代理：将外部子进程的明文 HTTP 流量纳入 ScopeGuard 与 TrafficStore。

设计边界
--------
1. **零裸出网破口**：仅监听本机回环 ``127.0.0.1:0``，上游转发 **100% 调用 ``ctx.http.request``**，
   天然经过 ``ScopeGuard.check_http``、QPS 限速与 ``traffic_window`` 落盘生成 ``traffic_id``。
2. **仅注入 HTTP_PROXY**：不设置 ``HTTPS_PROXY``、不做自签 CA 劫持，避免破坏子进程 TLS 校验。
3. **严格遵守执行租约**：绑定调用级 ``ExecutionLease``，工具超时或结束后晚到请求立即拒绝（403）。
"""
from __future__ import annotations

import base64
import threading
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from ..scope import ExecutionLease, execution_window
from ..traffic import TrafficStore, traffic_window

_HOP_BY_HOP = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "proxy-connection",
})
_ACTIVE_PROXY_LOCK = threading.Lock()
_ACTIVE_PROXY_PORTS: set[int] = set()


def is_trina_proxy_url(proxy_url: str) -> bool:
    """判断给定代理 URL 是否指向 Trina 自身开启的本地回环透明代理。"""
    if not proxy_url:
        return False
    parsed = urlsplit(str(proxy_url).strip())
    host = (parsed.hostname or "").casefold()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False
    if (parsed.username or "").startswith("tp-"):
        return True
    port = parsed.port
    if port is None:
        return False
    with _ACTIVE_PROXY_LOCK:
        return port in _ACTIVE_PROXY_PORTS


@dataclass
class _ProxyBinding:
    token: str
    http_client: Any
    traffic_store: TrafficStore
    call_id: str
    lease: ExecutionLease | None
    required_level: str
    foreground: bool = True


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class TaskHttpProxy:
    """每个会话按需懒启动一个本地回环代理，随 BackgroundJobs.close() 自动回收。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._bindings: dict[str, _ProxyBinding] = {}
        self._fg_stack: list[str] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._closed = False
        self.port = 0

    def _ensure_started(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("TaskHttpProxy 已关闭")
            if self._server is not None:
                return
            proxy_ref = self

            class Handler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                    return

                def _handle_proxy(self) -> None:
                    if self.command.upper() == "CONNECT":
                        self._reply(501, b"HTTPS CONNECT is not proxied by Trina HTTP capture", {})
                        return
                    binding = proxy_ref._resolve_binding(self.headers.get("Proxy-Authorization", ""))
                    if binding is None:
                        self._reply(403, b"No active Trina tool execution lease", {})
                        return
                    if binding.lease is not None:
                        try:
                            binding.lease.check()
                        except RuntimeError:
                            self._reply(403, b"Trina tool execution lease expired", {})
                            return
                    target_url = self.path
                    if not target_url.startswith(("http://", "https://")):
                        host = self.headers.get("Host", "")
                        if not host:
                            self._reply(400, b"Missing Host header", {})
                            return
                        path_part = target_url if target_url.startswith("/") else "/" + target_url
                        target_url = f"http://{host}{path_part}"
                    length = 0
                    try:
                        length = max(0, int(self.headers.get("Content-Length") or 0))
                    except ValueError:
                        length = 0
                    if length > 2_000_000:
                        self._reply(413, b"Request body too large for capture proxy", {})
                        return
                    raw_body = self.rfile.read(length) if length > 0 else b""
                    forward_headers = {
                        k: v for k, v in self.headers.items()
                        if k.lower() not in _HOP_BY_HOP
                    }
                    try:
                        if binding.lease is not None:
                            with execution_window(binding.lease), traffic_window(binding.traffic_store, binding.call_id):
                                result = binding.http_client.request(
                                    self.command.upper(),
                                    target_url,
                                    data=raw_body if raw_body else None,
                                    headers=forward_headers,
                                    allow_redirects=False,
                                    required_level=binding.required_level,
                                )
                        else:
                            with traffic_window(binding.traffic_store, binding.call_id):
                                result = binding.http_client.request(
                                    self.command.upper(),
                                    target_url,
                                    data=raw_body if raw_body else None,
                                    headers=forward_headers,
                                    allow_redirects=False,
                                    required_level=binding.required_level,
                                )
                    except Exception as exc:  # noqa: BLE001
                        self._reply(502, f"Trina proxy error: {exc}".encode("utf-8", "replace"), {})
                        return

                    if result.error and not result.status:
                        status = 403 if "护栏拒绝" in result.error else 502
                        extra_hdrs = {"X-Trina-Traffic-Id": result.traffic_id} if result.traffic_id else {}
                        self._reply(status, result.error.encode("utf-8", "replace"), extra_hdrs)
                        return

                    resp_headers = {
                        k: v for k, v in (result.headers or {}).items()
                        if k.lower() not in _HOP_BY_HOP and k.lower() not in {"content-encoding", "content-length"}
                    }
                    if result.traffic_id:
                        resp_headers["X-Trina-Traffic-Id"] = result.traffic_id
                    body_bytes = (result.body or "").encode("utf-8", "replace")
                    self._reply(result.status or 200, body_bytes, resp_headers)

                def _reply(self, code: int, body: bytes, headers: dict[str, str]) -> None:
                    try:
                        self.send_response(code)
                        for k, v in headers.items():
                            self.send_header(k, v)
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Connection", "close")
                        self.end_headers()
                        if self.command.upper() != "HEAD" and body:
                            self.wfile.write(body)
                    except OSError:
                        pass
                    self.close_connection = True

                do_GET = _handle_proxy
                do_POST = _handle_proxy
                do_PUT = _handle_proxy
                do_DELETE = _handle_proxy
                do_PATCH = _handle_proxy
                do_HEAD = _handle_proxy
                do_OPTIONS = _handle_proxy
                do_CONNECT = _handle_proxy

            server = _QuietThreadingHTTPServer(("127.0.0.1", 0), Handler)
            self._server = server
            self.port = int(server.server_address[1])
            with _ACTIVE_PROXY_LOCK:
                _ACTIVE_PROXY_PORTS.add(self.port)
            self._thread = threading.Thread(target=server.serve_forever, name="trina-http-proxy", daemon=True)
            self._thread.start()

    def register(
        self,
        *,
        http_client: Any,
        traffic_store: TrafficStore,
        call_id: str,
        lease: ExecutionLease | None,
        required_level: str = "detect",
        foreground: bool = True,
    ) -> tuple[str, str]:
        """注册一次外部命令绑定的代理上下文，返回 (token, proxy_url)。"""
        self._ensure_started()
        token = "tp-" + uuid.uuid4().hex[:16]
        binding = _ProxyBinding(
            token=token,
            http_client=http_client,
            traffic_store=traffic_store,
            call_id=call_id,
            lease=lease,
            required_level=required_level or "detect",
            foreground=foreground,
        )
        with self._lock:
            self._bindings[token] = binding
            if foreground:
                self._fg_stack.append(token)
        return token, f"http://{token}:x@127.0.0.1:{self.port}"

    def unregister(self, token: str) -> None:
        if not token:
            return
        with self._lock:
            self._bindings.pop(token, None)
            while token in self._fg_stack:
                self._fg_stack.remove(token)

    def _resolve_binding(self, auth_header: str) -> _ProxyBinding | None:
        token = ""
        if auth_header and auth_header.lower().startswith("basic "):
            raw = auth_header[6:].strip()
            try:
                decoded = base64.b64decode(raw).decode("utf-8", "replace")
                token = decoded.split(":", 1)[0].strip()
            except Exception:  # noqa: BLE001
                token = ""
        with self._lock:
            if token and token in self._bindings:
                return self._bindings[token]
            # 某些简易 HTTP 客户端忽略代理 URL 中的 userinfo；回退至最近活跃前台绑定
            for fg_token in reversed(self._fg_stack):
                candidate = self._bindings.get(fg_token)
                if candidate is not None:
                    return candidate
            return None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._bindings.clear()
            self._fg_stack.clear()
            server = self._server
            self._server = None
            thread = self._thread
            self._thread = None
            port = self.port
            self.port = 0
        if port:
            with _ACTIVE_PROXY_LOCK:
                _ACTIVE_PROXY_PORTS.discard(port)
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except OSError:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)


def proxy_url_host(url: str) -> str:
    return urlsplit(url).hostname or ""
