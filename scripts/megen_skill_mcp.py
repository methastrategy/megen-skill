#!/usr/bin/env python3
"""
Thin Stdlib-Only MCP Stdio Wrapper (`megen_skill_mcp.py`) for meAnima Studio / megen-skill Bridge.

Exposes high-ROI tools over JSON-RPC 2.0 (newline-delimited stdio) that forward
strictly to the local loopback bridge (http://127.0.0.1:4173 by default).
Zero external dependencies required.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_BRIDGE_URL = os.environ.get("MEGEN_BRIDGE_URL", "http://127.0.0.1:4173").rstrip("/")
PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "megen_health",
        "description": "Check meGen loopback bridge health, capabilities (edgeTts, geminiCli, playwright, ffmpeg, servesUi), and active project directory.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "megen_get_project",
        "description": "Read the active project.json from the running meAnima / meGen bridge.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "megen_update_project",
        "description": "Save an updated project.json (shots, actors, subtitles, audio, publishMeta) to the running bridge (preserves same-project user camera locks).",
        "inputSchema": {
            "type": "object",
            "properties": {"project": {"type": "object", "description": "Valid meGen project.json v1.1 object"}},
            "required": ["project"],
        },
    },
    {
        "name": "megen_upload_asset",
        "description": "Upload a local PNG/JPEG/WEBP cutaway image into the active project's assets/ folder.",
        "inputSchema": {
            "type": "object",
            "properties": {"filePath": {"type": "string", "description": "Absolute local path to a .png, .jpg, .jpeg, or .webp file"}},
            "required": ["filePath"],
        },
    },
    {
        "name": "megen_upload_audio",
        "description": "Upload a local WAV or MP3 voiceover file (<= 15 MB) into the active project's audio/ folder.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filePath": {"type": "string", "description": "Absolute local path to a .wav or .mp3 file"},
                "shotId": {"type": "string", "description": "Optional shot ID prefix for the uploaded audio"},
            },
            "required": ["filePath"],
        },
    },
    {
        "name": "megen_generate_voice_mix",
        "description": "Synthesize Thai voiceover (multi-voice edge-tts / gemini / wav) and mix copyright-safe procedural SFX & BGM into audio/master_mix.wav.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["auto", "edge", "gemini", "wav"], "default": "auto"},
                "voiceId": {"type": "string", "description": "Optional voice override for a single shot"},
                "shotId": {"type": "string", "description": "Optional single shot ID to regenerate"},
            },
        },
    },
    {
        "name": "megen_render_mp4",
        "description": "Start deterministic Full HD (1080p) or draft (720p) MP4 render via the bridge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "resolution": {"type": "string", "enum": ["1080p", "720p"], "default": "1080p"},
                "outFile": {"type": "string", "default": "out/short_9x16.mp4"},
            },
        },
    },
    {
        "name": "megen_render_thumbnail",
        "description": "Render a crisp cover thumbnail PNG at the requested timestamp (in seconds).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyframeTime": {"type": "number", "default": 1.0, "minimum": 0},
                "resolution": {"type": "string", "enum": ["1080p", "720p"], "default": "1080p"},
                "outFile": {"type": "string", "default": "out/cover.png"},
            },
        },
    },
]


def _validate_bridge_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "http" or (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost"):
        raise ValueError(f"MEGEN_BRIDGE_URL must be an http:// loopback URL (got {url!r})")
    return url.rstrip("/")


def _http_json(method: str, base_url: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 120) -> dict[str, Any]:
    safe_base = _validate_bridge_url(base_url)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{safe_base}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc


def call_tool(name: str, arguments: dict[str, Any], bridge_url: str = DEFAULT_BRIDGE_URL) -> dict[str, Any]:
    if name == "megen_health":
        return _http_json("GET", bridge_url, "/api/health", timeout=10)
    if name == "megen_get_project":
        return _http_json("GET", bridge_url, "/api/project", timeout=15)
    if name == "megen_update_project":
        project = arguments.get("project")
        if not isinstance(project, dict):
            raise ValueError("'project' must be a JSON object")
        return _http_json("PUT", bridge_url, "/api/project", project, timeout=20)
    if name == "megen_upload_asset":
        file_path = Path(str(arguments.get("filePath") or "")).expanduser().resolve()
        if not file_path.is_file():
            raise FileNotFoundError(f"Asset file not found: {file_path}")
        if file_path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Image exceeds 8 MB limit")
        b64 = base64.b64encode(file_path.read_bytes()).decode("ascii")
        return _http_json("POST", bridge_url, "/api/assets/upload", {"filename": file_path.name, "dataBase64": b64}, timeout=30)
    if name == "megen_upload_audio":
        file_path = Path(str(arguments.get("filePath") or "")).expanduser().resolve()
        if not file_path.is_file():
            raise FileNotFoundError(f"Audio file not found: {file_path}")
        if file_path.stat().st_size > 15 * 1024 * 1024:
            raise ValueError("Audio exceeds 15 MB limit")
        b64 = base64.b64encode(file_path.read_bytes()).decode("ascii")
        payload: dict[str, Any] = {"filename": file_path.name, "dataBase64": b64}
        if arguments.get("shotId"):
            payload["shotId"] = str(arguments["shotId"])
        return _http_json("POST", bridge_url, "/api/audio/upload", payload, timeout=45)
    if name == "megen_generate_voice_mix":
        body = {k: v for k, v in arguments.items() if k in ("provider", "voiceId", "shotId") and v is not None}
        return _http_json("POST", bridge_url, "/api/tts/generate", body, timeout=180)
    if name == "megen_render_mp4":
        health = _http_json("GET", bridge_url, "/api/health", timeout=10)
        body: dict[str, Any] = {
            "resolution": str(arguments.get("resolution") or "1080p"),
            "outFile": str(arguments.get("outFile") or "out/short_9x16.mp4"),
        }
        if health.get("servesUi"):
            body["renderUrl"] = f"{_validate_bridge_url(bridge_url)}/?render=1&bridge={urllib.parse.quote(bridge_url, safe='')}"
            body["selector"] = "#renderRoot"
        return _http_json("POST", bridge_url, "/api/render/mp4", body, timeout=30)
    if name == "megen_render_thumbnail":
        health = _http_json("GET", bridge_url, "/api/health", timeout=10)
        body = {
            "keyframeTime": float(arguments.get("keyframeTime", 1.0)),
            "resolution": str(arguments.get("resolution") or "1080p"),
            "outFile": str(arguments.get("outFile") or "out/cover.png"),
        }
        if health.get("servesUi"):
            body["renderUrl"] = f"{_validate_bridge_url(bridge_url)}/?render=1&bridge={urllib.parse.quote(bridge_url, safe='')}"
            body["selector"] = "#renderRoot"
        return _http_json("POST", bridge_url, "/api/render/thumbnail", body, timeout=60)
    raise ValueError(f"Unknown tool: {name}")


def handle_rpc(msg: dict[str, Any], bridge_url: str = DEFAULT_BRIDGE_URL) -> dict[str, Any] | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "megen-skill-mcp", "version": "1.1.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        tool_name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        try:
            res = call_tool(tool_name, args, bridge_url=bridge_url)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                },
            }
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> int:
    bridge_url = _validate_bridge_url(DEFAULT_BRIDGE_URL)
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_rpc(msg, bridge_url=bridge_url)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
