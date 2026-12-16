"""内容寻址的大载荷存储。

SQLite 只保存结构化字段、短摘要、SHA-256 与相对路径；大响应体、截图、
DOM 快照和进程输出按内容寻址写入 ``blobs/<sha256[:2]>/<sha256>``。
文件后端与内存后端（``:memory:`` 会话存储）使用同一套引用格式。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any

BLOB_MARKER = "$trina_blob"
INLINE_LIMIT = 16 * 1024
PAYLOAD_LIMIT = 128 * 1024


class BlobMissingError(RuntimeError):
    """被引用的 blob 不存在或内容哈希不匹配。"""


class BlobStore:
    """按 SHA-256 寻址的二进制/文本存储；目录和内存两种后端。"""

    def __init__(self, root: str | Path | None = None, *, memory: bool = False):
        self.memory = bool(memory) or root is None
        self.root: Path | None = None if self.memory else Path(root)
        self._mem: dict[str, bytes] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _relative(sha: str) -> str:
        return f"blobs/{sha[:2]}/{sha}"

    def put_bytes(self, raw: bytes, *, media_type: str = "") -> dict[str, Any]:
        if not isinstance(raw, (bytes, bytearray, memoryview)):
            raise TypeError("BlobStore.put_bytes 需要 bytes")
        data = bytes(raw)
        sha = hashlib.sha256(data).hexdigest()
        if self.memory:
            with self._lock:
                self._mem.setdefault(sha, data)
        else:
            assert self.root is not None
            path = self.root / sha[:2] / sha
            if not path.is_file():
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(f".{sha}.{uuid.uuid4().hex}.tmp")
                try:
                    tmp.write_bytes(data)
                    os.replace(tmp, path)
                finally:
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
        return {"sha256": sha, "size": len(data), "path": self._relative(sha), "media_type": media_type}

    def put_text(self, text: str, *, media_type: str = "text/plain; charset=utf-8") -> dict[str, Any]:
        return self.put_bytes(str(text).encode("utf-8"), media_type=media_type)

    def get_bytes(self, sha: str) -> bytes:
        if self.memory:
            with self._lock:
                data = self._mem.get(sha)
            if data is None:
                raise BlobMissingError(f"blob 缺失: {self._relative(sha)}")
            return data
        assert self.root is not None
        path = self.root / sha[:2] / sha
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise BlobMissingError(f"blob 缺失: {self._relative(sha)}") from exc
        actual = hashlib.sha256(data).hexdigest()
        if actual != sha:
            raise BlobMissingError(f"blob 哈希不匹配: {self._relative(sha)} (actual {actual})")
        return data

    def descriptor(self, ref: dict[str, Any], *, encoding: str = "utf-8",
                   preview: str = "") -> dict[str, Any]:
        return {
            BLOB_MARKER: True,
            "sha256": ref["sha256"],
            "size": ref["size"],
            "path": ref["path"],
            "encoding": encoding,
            "preview": preview,
        }

    @staticmethod
    def is_descriptor(value: Any) -> bool:
        return isinstance(value, dict) and value.get(BLOB_MARKER) is True

    def _externalize_value(self, value: Any, limit: int) -> Any:
        if isinstance(value, str):
            raw = value.encode("utf-8")
            if len(raw) <= limit:
                return value
            ref = self.put_bytes(raw, media_type="application/octet-stream")
            return self.descriptor(ref, encoding="utf-8", preview=value[:240])
        if isinstance(value, (bytes, bytearray, memoryview)):
            ref = self.put_bytes(bytes(value), media_type="application/octet-stream")
            preview = base64.b64encode(bytes(value)[:120]).decode("ascii")
            return self.descriptor(ref, encoding="binary", preview=preview)
        if isinstance(value, dict):
            return {str(key): self._externalize_value(item, limit) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._externalize_value(item, limit) for item in value]
        return value

    def externalize(self, value: Any, *, limit: int = INLINE_LIMIT,
                    wrap_limit: int | None = None) -> Any:
        """递归外置过大的字符串/字节；可选地把仍然过大的整体结构打包为一个 JSON blob。"""
        result = self._externalize_value(value, limit)
        if wrap_limit and wrap_limit > 0:
            try:
                encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"), default=str)
            except (TypeError, ValueError):
                return result
            if len(encoded.encode("utf-8")) > wrap_limit:
                ref = self.put_text(encoded, media_type="application/json")
                return self.descriptor(ref, encoding="json", preview=encoded[:240])
        return result

    def rehydrate(self, value: Any) -> Any:
        if self.is_descriptor(value):
            sha = str(value.get("sha256") or "")
            raw = self.get_bytes(sha)
            encoding = str(value.get("encoding") or "utf-8")
            if encoding == "json":
                parsed = json.loads(raw.decode("utf-8"))
                return self.rehydrate(parsed)
            if encoding == "binary":
                return raw
            return raw.decode("utf-8", "replace")
        if isinstance(value, dict):
            return {key: self.rehydrate(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.rehydrate(item) for item in value]
        return value

    def pack_json(self, value: Any, *, limit: int = INLINE_LIMIT) -> str:
        """把 JSON 结构写入列；超过阈值时存成整体 blob 并返回描述 JSON。"""
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        if len(encoded.encode("utf-8")) <= limit:
            return encoded
        ref = self.put_text(encoded, media_type="application/json")
        return json.dumps(self.descriptor(ref, encoding="json", preview=encoded[:240]), ensure_ascii=False)

    def unpack_json(self, raw: str | None, default: Any = None) -> Any:
        if not raw:
            return default
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return default
        return self.rehydrate(value)


__all__ = [
    "BLOB_MARKER", "INLINE_LIMIT", "PAYLOAD_LIMIT", "BlobMissingError", "BlobStore",
]
