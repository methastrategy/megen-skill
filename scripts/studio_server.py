#!/usr/bin/env python3
"""
Local Loopback Bridge Server (127.0.0.1) for megen-skill <-> meAnima Studio.

Stdlib-only HTTP + Server-Sent Events (SSE) server:
  - Binds strictly to 127.0.0.1 (never 0.0.0.0)
  - Confinement: every path validated with Path.resolve().is_relative_to(project_root)
  - Preserves user-locked cameras (`cameraLockedByUser: true`) on project merges
  - Triggers tts_bridge.py and render_engine.py safely in background threads
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import math
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_PORT = 4173
MAX_JSON_BODY_BYTES = 2 * 1024 * 1024  # 2 MB cap on PUT/POST JSON payloads
MAX_UPLOAD_JSON_BYTES = 12 * 1024 * 1024  # 12 MB JSON wrapper for up to 8 MB binary image
MAX_UPLOAD_IMAGE_BYTES = 8 * 1024 * 1024
MAX_UPLOAD_AUDIO_BYTES = 15 * 1024 * 1024  # 15 MB decoded audio limit
MAX_AUDIO_JSON_BYTES = 22 * 1024 * 1024
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_AUDIO_EXTS = {".wav", ".mp3"}


def _sniff_audio_ext(data: bytes) -> str | None:
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"
    if len(data) >= 3 and data[:3] == b"ID3":
        return ".mp3"
    if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
        return ".mp3"
    return None


def save_uploaded_audio(
    project_dir: Path, filename: str, raw_bytes: bytes, shot_id: str | None = None
) -> dict[str, Any]:
    """Validate and save an uploaded WAV/MP3 voiceover strictly inside project_dir/audio/."""
    if not raw_bytes or len(raw_bytes) > MAX_UPLOAD_AUDIO_BYTES:
        raise ValueError(f"Audio must be between 1 byte and {MAX_UPLOAD_AUDIO_BYTES} bytes.")
    suffix = Path(filename or "").suffix.lower()
    if suffix not in ALLOWED_AUDIO_EXTS:
        raise ValueError(f"Unsupported audio extension: {suffix or '(none)'}")
    sniffed = _sniff_audio_ext(raw_bytes)
    if sniffed is None:
        raise ValueError("File bytes are not a valid WAV or MP3 audio file.")
    stem_raw = shot_id if shot_id else Path(filename).stem
    stem = re.sub(r"[^a-zA-Z0-9_-]", "_", stem_raw).strip("_")[:40] or "voice"
    digest = hashlib.sha256(raw_bytes).hexdigest()[:8]
    rel_path = f"audio/{stem}_{digest}{sniffed}"
    target = _safe_resolve(project_dir, rel_path)
    audio_root = (project_dir.resolve() / "audio").resolve()
    if not target.is_relative_to(audio_root):
        raise PermissionError("Upload destination escapes audio/ directory.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw_bytes)
    return {"ok": True, "path": rel_path, "url": f"/api/assets/{rel_path}", "bytes": len(raw_bytes)}
ALLOWED_ORIGIN_RE = re.compile(
    r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|tauri://localhost|https://meanima\.vercel\.app)$",
    re.IGNORECASE,
)
ALLOWED_HOST_RE = re.compile(r"^(127\.0\.0\.1|localhost)(:\d+)?$", re.IGNORECASE)


def _sniff_image_ext(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def save_uploaded_image(project_dir: Path, filename: str, raw_bytes: bytes) -> dict[str, Any]:
    """Validate and save an uploaded cutaway/backdrop image strictly inside project_dir/assets/."""
    if not raw_bytes or len(raw_bytes) > MAX_UPLOAD_IMAGE_BYTES:
        raise ValueError(f"Image must be between 1 byte and {MAX_UPLOAD_IMAGE_BYTES} bytes.")
    suffix = Path(filename or "").suffix.lower()
    if suffix not in ALLOWED_IMAGE_EXTS:
        raise ValueError(f"Unsupported image extension: {suffix or '(none)'}")
    sniffed = _sniff_image_ext(raw_bytes)
    if sniffed is None:
        raise ValueError("File bytes are not a valid PNG, JPEG, or WEBP image.")
    if sniffed == ".jpg" and suffix in (".jpg", ".jpeg"):
        final_ext = suffix
    else:
        final_ext = sniffed
    stem = re.sub(r"[^a-zA-Z0-9_-]", "_", Path(filename).stem).strip("_")[:40] or "cutaway"
    digest = hashlib.sha256(raw_bytes).hexdigest()[:8]
    rel_path = f"assets/{stem}_{digest}{final_ext}"
    target = _safe_resolve(project_dir, rel_path)
    assets_root = (project_dir.resolve() / "assets").resolve()
    if not target.is_relative_to(assets_root):
        raise PermissionError("Upload destination escapes assets/ directory.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw_bytes)
    return {"ok": True, "path": rel_path, "url": f"/api/assets/{rel_path}", "bytes": len(raw_bytes)}


def resolve_render_dimensions(aspect: str, resolution: str = "1080p") -> tuple[int, int]:
    is_draft = str(resolution or "1080p").lower() == "720p"
    if aspect == "16:9":
        return (1280, 720) if is_draft else (1920, 1080)
    return (720, 1280) if is_draft else (1080, 1920)


def _is_loopback_http_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme.lower() == "http" and (parsed.hostname or "").lower() in ("127.0.0.1", "localhost")

DEMO_PROJECT: dict[str, Any] = {
    "schemaVersion": "1.1",
    "projectId": "guest-floor-18",
    "title": "แขกไม่ได้รับเชิญ ชั้น 18",
    "aspectRatio": "9:16",
    "fps": 24,
    "shotGapSec": 0.3,
    "environment": {
        "preset": "bangkok-night-condo",
        "rainIntensity": 0.72,
        "flickerStrength": 0.45,
        "ambientColor": "#161e34",
        "keyLightColor": "#ff7b54",
    },
    "actor": {
        "name": "นนท์",
        "style": "r15-cel-outline",
        "hairStyle": "short",
        "outlineThickness": 0.025,
        "palette": {
            "skin": "#f2c9a0",
            "shirt": "#2b3a55",
            "pants": "#161b26",
            "hair": "#141418",
        },
        "propType": "phone",
        "propScreenText": [
            "00:42",
            "แจ้งเตือนหน้าห้อง",
            "อย่าเปิดประตู",
            "สายไม่ได้รับ (18)",
        ],
    },
    "actors": [
        {
            "id": "actor-nont",
            "name": "นนท์",
            "role": "เจ้าของห้อง 1804",
            "voiceId": "th-TH-NiwatNeural",
            "position": "left",
            "style": "r15-cel-outline",
            "hairStyle": "short",
            "outlineThickness": 0.025,
            "palette": {
                "skin": "#f2c9a0",
                "shirt": "#2b3a55",
                "pants": "#161b26",
                "hair": "#141418",
            },
            "propType": "phone",
            "propScreenText": [
                "00:42",
                "แจ้งเตือนหน้าห้อง",
                "อย่าเปิดประตู",
                "สายไม่ได้รับ (18)",
            ],
        },
        {
            "id": "actor-may",
            "name": "เมย์",
            "role": "แฟนสาว",
            "voiceId": "th-TH-PremwadeeNeural",
            "position": "right",
            "style": "r15-cel-outline",
            "hairStyle": "long",
            "outlineThickness": 0.025,
            "palette": {
                "skin": "#f6d5b8",
                "shirt": "#7a2e4d",
                "pants": "#1b1d28",
                "hair": "#2a1c1a",
            },
            "propType": "none",
            "propScreenText": [
                "00:42",
                "ข้อความเข้า",
                "อยู่เชียงใหม่",
                "อย่าเปิด!",
            ],
        },
    ],
    "audio": {
        "bgmMood": "horror-drone",
        "bgmVolume": 0.3,
        "sfxVolume": 0.78,
        "subtitleStyle": "tiktok-bold",
    },
    "publishMeta": {
        "genre": "horror",
        "hookLine": "เที่ยงคืนสี่สิบสอง... มีสายเตือนว่าแฟนผมยืนอยู่หน้าห้อง",
        "hashtags": [
            "#เรื่องหลอน",
            "#ละครสั้น",
            "#หักมุม",
            "#ผีคอนโด",
            "#Shorts",
            "#TikTokไทย",
        ],
    },
    "shots": [
        {
            "id": "shot-01",
            "label": "Hook — แจ้งเตือนเที่ยงคืน",
            "durationSec": 4.8,
            "durationSource": "estimate",
            "camera": {"pos": [0.55, 1.5, 3.35], "target": [-0.75, 1.24, 0.06], "fov": 42},
            "cameraPreset": "close-up",
            "cameraMotion": "static",
            "cameraLockedByUser": False,
            "speakerId": "actor-nont",
            "expression": "shock",
            "pose": "hold-phone",
            "secondaryPose": "idle",
            "secondaryExpression": "neutral",
            "sfxCue": "phone-buzz",
            "subtitleTh": "เที่ยงคืนสี่สิบสอง... กล้องหน้าห้องแจ้งเตือนว่ามีคนมายืนนิ่งอยู่หน้าประตู ทั้งที่เมย์บอกจะกลับพรุ่งนี้",
            "voice": {
                "provider": "edge",
                "voiceId": "th-TH-NiwatNeural",
                "audioFile": "audio/shot-01.wav",
                "envelopeFile": "audio/shot-01.env.json",
            },
        },
        {
            "id": "shot-02",
            "label": "เสียงเคาะประตู",
            "durationSec": 4.2,
            "durationSource": "estimate",
            "camera": {"pos": [0.0, 1.48, 4.75], "target": [0.0, 1.24, 0.0], "fov": 46},
            "cameraPreset": "two-shot",
            "cameraMotion": "handheld-shake",
            "cameraLockedByUser": False,
            "speakerId": "actor-may",
            "expression": "tense",
            "pose": "look-back",
            "secondaryPose": "talk-gesture",
            "secondaryExpression": "neutral",
            "sfxCue": "door-knock",
            "subtitleTh": "นนท์... เปิดประตูให้เมย์หน่อยสิ ลืมคีย์การ์ด ข้างนอกฝนตกแรงมากเลยนะ",
            "voice": {
                "provider": "edge",
                "voiceId": "th-TH-PremwadeeNeural",
                "audioFile": "audio/shot-02.wav",
                "envelopeFile": "audio/shot-02.env.json",
            },
        },
        {
            "id": "shot-03",
            "label": "ความจริงที่ช็อก",
            "durationSec": 4.6,
            "durationSource": "estimate",
            "camera": {"pos": [0.1, 1.48, 4.65], "target": [0.0, 1.24, 0.0], "fov": 46},
            "cameraPreset": "medium",
            "cameraMotion": "slow-pull",
            "cameraLockedByUser": False,
            "speakerId": "actor-may",
            "expression": "tense",
            "pose": "look-back",
            "secondaryPose": "talk-gesture",
            "secondaryExpression": "shock",
            "sfxCue": "sting-hit",
            "subtitleTh": "นนท์อย่าเปิดนะ! เมย์ยังติดฝนอยู่ สนามบินเชียงใหม่... คนที่อยู่หน้าห้องไม่ใช่เมย์!",
            "voice": {
                "provider": "edge",
                "voiceId": "th-TH-PremwadeeNeural",
                "audioFile": "audio/shot-03.wav",
                "envelopeFile": "audio/shot-03.env.json",
            },
        },
    ],
}

DEMO_RENDER_HTML = """<!doctype html>
<html lang="th">
<head>
  <meta charset="UTF-8" />
  <title>meGen Deterministic 3D Cutscene</title>
  <style>
    html, body { margin: 0; padding: 0; background: #090a0f; overflow: hidden; }
    canvas { display: block; width: 100vw; height: 100vh; }
  </style>
</head>
<body>
  <canvas id="masterCanvas"></canvas>
  <script>
    const PROJECT = __PROJECT_JSON__;
    const canvas = document.getElementById('masterCanvas');
    const ctx = canvas.getContext('2d');
    function resize() {
      canvas.width = window.innerWidth || 720;
      canvas.height = window.innerHeight || 1280;
    }
    resize();
    window.addEventListener('resize', resize);

    function activeShot(t) {
      let cursor = 0;
      for (const s of PROJECT.shots) {
        const d = Math.max(0.5, Number(s.durationSec || 4));
        if (t < cursor + d) return { shot: s, localT: t - cursor, dur: d };
        cursor += d;
      }
      const last = PROJECT.shots[PROJECT.shots.length - 1];
      return { shot: last, localT: last.durationSec || 4, dur: last.durationSec || 4 };
    }

    window.renderFrame = function (tSec) {
      const w = canvas.width, h = canvas.height;
      const { shot, localT, dur } = activeShot(tSec);
      const flicker = 0.78 + 0.22 * Math.sin(tSec * 29) * (PROJECT.environment.flickerStrength || 0.4);
      const bg = ctx.createLinearGradient(0, 0, 0, h);
      bg.addColorStop(0, '#0b1020');
      bg.addColorStop(0.65, '#151c33');
      bg.addColorStop(1, '#090b12');
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, w, h);

      // Window rain streaks
      ctx.strokeStyle = 'rgba(180,210,255,0.22)';
      ctx.lineWidth = 2;
      for (let i = 0; i < 42; i++) {
        const rx = ((i * 97 + tSec * 30) % (w + 60)) - 30;
        const ry = ((i * 173 + tSec * 520) % (h + 80)) - 40;
        ctx.beginPath(); ctx.moveTo(rx, ry); ctx.lineTo(rx - 8, ry + 34); ctx.stroke();
      }

      // Ground contact shadow
      ctx.fillStyle = 'rgba(0,0,0,0.48)';
      ctx.beginPath();
      ctx.ellipse(w * 0.5, h * 0.72, w * 0.20, h * 0.025, 0, 0, Math.PI * 2);
      ctx.fill();

      // Stylized R15 cel-shaded silhouette + ink outline
      const cx = w * 0.5 + Math.sin(localT * 1.8) * 14;
      const cy = h * 0.48 + Math.sin(tSec * 3.1) * 4;
      ctx.lineWidth = Math.max(4, w * 0.008);
      ctx.strokeStyle = '#07090f';
      // Torso
      ctx.fillStyle = PROJECT.actor.palette.shirt;
      ctx.fillRect(cx - w * 0.12, cy, w * 0.24, h * 0.18);
      ctx.strokeRect(cx - w * 0.12, cy, w * 0.24, h * 0.18);
      // Head
      ctx.fillStyle = PROJECT.actor.palette.skin;
      ctx.fillRect(cx - w * 0.085, cy - h * 0.11, w * 0.17, h * 0.105);
      ctx.strokeRect(cx - w * 0.085, cy - h * 0.11, w * 0.17, h * 0.105);
      // Phone glow
      ctx.fillStyle = `rgba(255,95,95,${0.85 * flicker})`;
      ctx.fillRect(cx + w * 0.10, cy + h * 0.02, w * 0.11, h * 0.11);
      ctx.strokeRect(cx + w * 0.10, cy + h * 0.02, w * 0.11, h * 0.11);
      ctx.fillStyle = '#ffffff';
      ctx.font = `bold ${Math.round(w * 0.032)}px "IBM Plex Sans Thai", "Tahoma", sans-serif`;
      ctx.textAlign = 'center';
      ctx.fillText(PROJECT.actor.propScreenText[0] || '07:14', cx + w * 0.155, cy + h * 0.082);

      // Shot tag + Thai subtitle in TikTok safe band
      ctx.fillStyle = 'rgba(255,255,255,0.68)';
      ctx.font = `600 ${Math.round(w * 0.026)}px "Inter", sans-serif`;
      ctx.textAlign = 'left';
      ctx.fillText(`${shot.id.toUpperCase()} · ${shot.label} (${localT.toFixed(1)}/${dur.toFixed(1)}s)`, w * 0.06, h * 0.07);

      const subY = h * 0.78;
      ctx.fillStyle = 'rgba(8,10,16,0.78)';
      ctx.fillRect(w * 0.06, subY - h * 0.045, w * 0.80, h * 0.085);
      ctx.fillStyle = '#f8fafc';
      ctx.font = `700 ${Math.round(w * 0.038)}px "IBM Plex Sans Thai", "Leelawadee UI", "Tahoma", sans-serif`;
      ctx.textAlign = 'center';
      ctx.fillText(shot.subtitleTh || '', w * 0.46, subY + h * 0.01);
    };
    window.imagesReady = true;
    window.renderFrame(0);
  </script>
</body>
</html>
"""


def _detect_capabilities() -> dict[str, bool]:
    has_ffmpeg = bool(shutil.which("ffmpeg"))
    if not has_ffmpeg:
        has_ffmpeg = importlib.util.find_spec("imageio_ffmpeg") is not None
    return {
        "edgeTts": importlib.util.find_spec("edge_tts") is not None or bool(shutil.which("edge-tts")),
        "geminiCli": bool(shutil.which("gemini-api")),
        "playwright": importlib.util.find_spec("playwright") is not None,
        "ffmpeg": has_ffmpeg,
    }


def _safe_resolve(root: Path, rel: str) -> Path:
    root_resolved = root.resolve()
    target = (root_resolved / rel).resolve()
    if not target.is_relative_to(root_resolved):
        raise PermissionError(f"Path traversal blocked: {rel}")
    return target


def _utf8_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    return env


def merge_project_preserving_locks(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Merge incoming project updates while preserving cameraLockedByUser overrides within the SAME projectId."""
    existing_id = str(existing.get("projectId") or "").strip()
    incoming_id = str(incoming.get("projectId") or "").strip()
    if existing_id and incoming_id and existing_id != incoming_id:
        merged = dict(incoming)
        cleaned_shots: list[dict[str, Any]] = []
        for raw_shot in incoming.get("shots", []):
            shot = dict(raw_shot)
            shot.pop("forceCameraOverwrite", None)
            cleaned_shots.append(shot)
        merged["shots"] = cleaned_shots
        return merged

    merged = dict(incoming)
    existing_shots = {
        str(s.get("id")): s for s in existing.get("shots", []) if isinstance(s, dict) and s.get("id")
    }
    out_shots: list[dict[str, Any]] = []
    for raw_shot in incoming.get("shots", []):
        shot = dict(raw_shot)
        sid = str(shot.get("id") or "")
        prev = existing_shots.get(sid)
        if prev and prev.get("cameraLockedByUser") and not shot.get("forceCameraOverwrite"):
            shot["camera"] = prev.get("camera", shot.get("camera"))
            shot["cameraLockedByUser"] = True
        shot.pop("forceCameraOverwrite", None)
        out_shots.append(shot)
    merged["shots"] = out_shots
    return merged


def init_demo_project(target_dir: Path) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "audio").mkdir(exist_ok=True)
    (target_dir / "out").mkdir(exist_ok=True)
    project_path = target_dir / "project.json"
    if not project_path.exists():
        project_path.write_text(
            json.dumps(DEMO_PROJECT, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    render_html = target_dir / "scene_render.html"
    project_json_str = project_path.read_text(encoding="utf-8")
    render_html.write_text(
        DEMO_RENDER_HTML.replace("__PROJECT_JSON__", project_json_str),
        encoding="utf-8",
    )
    return project_path


class StudioState:
    def __init__(self, project_dir: Path, static_dir: Path | None = None):
        self.project_dir = project_dir.resolve()
        self.static_dir = static_dir.resolve() if static_dir and static_dir.is_dir() else None
        self.project_file = self.project_dir / "project.json"
        self.lock = threading.Lock()
        self.subscribers: list[queue.Queue[str]] = []
        self.render_job: dict[str, Any] = {"status": "idle", "progress": "", "output": None, "error": None}
        self._stop = threading.Event()

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        msg = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        with self.lock:
            dead: list[queue.Queue[str]] = []
            for q in self.subscribers:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.subscribers.remove(q)

    def start_watcher(self) -> threading.Thread:
        def _loop() -> None:
            last_mtime = self.project_file.stat().st_mtime if self.project_file.exists() else 0.0
            while not self._stop.is_set():
                time.sleep(0.25)
                if self.project_file.exists():
                    cur = self.project_file.stat().st_mtime
                    if cur != last_mtime:
                        last_mtime = cur
                        self.publish("project-changed", {"mtime": cur})

        t = threading.Thread(target=_loop, daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()


def make_handler(state: StudioState):
    class BridgeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # keep stdout clean

        def _set_cors(self) -> None:
            origin = self.headers.get("Origin", "")
            if origin and ALLOWED_ORIGIN_RE.match(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, PUT, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def _check_host(self) -> bool:
            host = self.headers.get("Host", "")
            if host and not ALLOWED_HOST_RE.match(host.strip()):
                self._send_json(403, {"ok": False, "error": "Non-loopback Host header rejected"})
                return False
            return True

        def _parse_content_length(self, max_limit: int) -> int | None:
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "Invalid Content-Length header"})
                return None
            if length < 0 or length > max_limit:
                self._send_json(413, {"ok": False, "error": f"Payload exceeds {max_limit // (1024 * 1024)} MB limit"})
                return None
            return length

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self._set_cors()
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:
            if not self._check_host():
                return
            self.send_response(204)
            self._set_cors()
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()

        def do_GET(self) -> None:
            if not self._check_host():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "version": "1.1.0",
                        "projectDir": str(state.project_dir),
                        "servesUi": state.static_dir is not None,
                        "capabilities": _detect_capabilities(),
                        "renderJob": state.render_job,
                    },
                )
                return

            if path == "/api/project":
                if not state.project_file.exists():
                    self._send_json(404, {"ok": False, "error": "project.json not found"})
                    return
                data = json.loads(state.project_file.read_text(encoding="utf-8"))
                self._send_json(200, {"ok": True, "project": data})
                return

            if path == "/api/events":
                q: queue.Queue[str] = queue.Queue(maxsize=64)
                with state.lock:
                    state.subscribers.append(q)
                self.send_response(200)
                self._set_cors()
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=15)
                            self.wfile.write(msg.encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with state.lock:
                        if q in state.subscribers:
                            state.subscribers.remove(q)
                return

            if path.startswith("/api/assets/"):
                rel = urllib.parse.unquote(path[len("/api/assets/") :])
                try:
                    target = _safe_resolve(state.project_dir, rel)
                except PermissionError:
                    self._send_json(403, {"ok": False, "error": "Forbidden path"})
                    return
                if not target.is_file():
                    self._send_json(404, {"ok": False, "error": "Asset not found"})
                    return
                raw = target.read_bytes()
                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                self.send_response(200)
                self._set_cors()
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if state.static_dir is not None and not path.startswith("/api/"):
                rel = urllib.parse.unquote(path.lstrip("/")) or "index.html"
                try:
                    target = _safe_resolve(state.static_dir, rel)
                except PermissionError:
                    self._send_json(403, {"ok": False, "error": "Forbidden path"})
                    return
                if not target.is_file():
                    if "." not in Path(rel).name:
                        target = state.static_dir / "index.html"
                    if not target.is_file():
                        self._send_json(404, {"ok": False, "error": "Static file not found"})
                        return
                raw = target.read_bytes()
                ext = target.suffix.lower()
                if ext == ".js" or ext == ".mjs":
                    ctype = "text/javascript; charset=utf-8"
                elif ext == ".css":
                    ctype = "text/css; charset=utf-8"
                elif ext == ".html":
                    ctype = "text/html; charset=utf-8"
                elif ext == ".svg":
                    ctype = "image/svg+xml"
                else:
                    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                self.send_response(200)
                self._set_cors()
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})

        def do_PUT(self) -> None:
            if not self._check_host():
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/api/project":
                self._send_json(404, {"ok": False, "error": "Unknown PUT endpoint"})
                return
            length = self._parse_content_length(MAX_JSON_BODY_BYTES)
            if length is None:
                return
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                incoming = json.loads(raw.decode("utf-8"))
                if not isinstance(incoming, dict) or not isinstance(incoming.get("shots"), list):
                    raise ValueError("Invalid project JSON: missing 'shots' array.")
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return

            with state.lock:
                if state.project_file.exists() and not incoming.get("overrideLocks"):
                    existing = json.loads(state.project_file.read_text(encoding="utf-8"))
                    merged = merge_project_preserving_locks(existing, incoming)
                else:
                    merged = dict(incoming)
                merged.pop("overrideLocks", None)
                state.project_file.write_text(
                    json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
            state.publish("project-changed", {"source": "api-put"})
            self._send_json(200, {"ok": True, "project": merged})

        def do_POST(self) -> None:
            if not self._check_host():
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/audio/upload":
                max_limit = MAX_AUDIO_JSON_BYTES
            elif parsed.path == "/api/assets/upload":
                max_limit = MAX_UPLOAD_JSON_BYTES
            else:
                max_limit = MAX_JSON_BODY_BYTES
            length = self._parse_content_length(max_limit)
            if length is None:
                return
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return

            if parsed.path == "/api/audio/upload":
                filename = str(body.get("filename") or "voice.wav")
                shot_id = str(body.get("shotId") or "").strip() or None
                payload_b64 = str(body.get("dataUrl") or body.get("dataBase64") or "")
                if payload_b64.startswith("data:"):
                    parts = payload_b64.split(",", 1)
                    if len(parts) != 2:
                        self._send_json(400, {"ok": False, "error": "Malformed data URL"})
                        return
                    payload_b64 = parts[1]
                try:
                    raw_audio = base64.b64decode(payload_b64, validate=True)
                    saved = save_uploaded_audio(state.project_dir, filename, raw_audio, shot_id=shot_id)
                except PermissionError as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                self._send_json(201, saved)
                return

            if parsed.path == "/api/assets/upload":
                filename = str(body.get("filename") or "cutaway.png")
                payload_b64 = str(body.get("dataUrl") or body.get("dataBase64") or "")
                if payload_b64.startswith("data:"):
                    parts = payload_b64.split(",", 1)
                    if len(parts) != 2:
                        self._send_json(400, {"ok": False, "error": "Malformed data URL"})
                        return
                    payload_b64 = parts[1]
                try:
                    raw_img = base64.b64decode(payload_b64, validate=True)
                    saved = save_uploaded_image(state.project_dir, filename, raw_img)
                except PermissionError as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                self._send_json(201, saved)
                return

            if parsed.path == "/api/tts/generate":
                provider = str(body.get("provider", "auto"))
                voice_id = body.get("voiceId")
                shot_id = body.get("shotId")
                cmd = [
                    sys.executable,
                    str(SCRIPT_DIR / "tts_bridge.py"),
                    "--project",
                    str(state.project_file),
                    "--provider",
                    provider,
                ]
                if voice_id:
                    cmd.extend(["--voice", str(voice_id)])
                if shot_id:
                    cmd.extend(["--shot", str(shot_id)])
                res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_utf8_env())
                if res.returncode != 0:
                    self._send_json(500, {"ok": False, "error": res.stderr.strip() or res.stdout.strip()})
                    return
                state.publish("project-changed", {"source": "tts"})
                self._send_json(200, json.loads(res.stdout))
                return

            if parsed.path == "/api/render/thumbnail":
                render_url = body.get("renderUrl")
                selector = str(body.get("selector", "#renderRoot" if render_url else "#masterCanvas"))
                html_rel = str(body.get("htmlFile", "scene_render.html"))
                out_rel = str(body.get("outFile", "out/cover.png"))
                try:
                    key_t = float(body.get("keyframeTime", 0.6))
                    if not math.isfinite(key_t) or key_t < 0:
                        raise ValueError("keyframeTime must be a finite non-negative number")
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                resolution = str(body.get("resolution", "1080p"))
                try:
                    out_abs = _safe_resolve(state.project_dir, out_rel)
                    html_abs = None if render_url else _safe_resolve(state.project_dir, html_rel)
                except PermissionError as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                    return
                if render_url:
                    if not isinstance(render_url, str) or not _is_loopback_http_url(render_url):
                        self._send_json(400, {"ok": False, "error": "renderUrl must be a loopback http://127.0.0.1 or http://localhost URL"})
                        return
                elif not html_abs or not html_abs.exists():
                    self._send_json(404, {"ok": False, "error": f"Render HTML not found: {html_rel}"})
                    return

                proj = json.loads(state.project_file.read_text(encoding="utf-8"))
                width, height = resolve_render_dimensions(str(proj.get("aspectRatio", "9:16")), resolution)
                cmd = [
                    sys.executable,
                    str(SCRIPT_DIR / "render_engine.py"),
                    "--out",
                    str(out_abs),
                    "--width",
                    str(width),
                    "--height",
                    str(height),
                    "--selector",
                    selector,
                    "--keyframe",
                    str(key_t),
                    "--keyframe-out",
                    str(out_abs),
                ]
                if render_url:
                    cmd.extend(["--url", str(render_url)])
                else:
                    cmd.extend(["--html", str(html_abs)])
                res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_utf8_env())
                if res.returncode != 0 or not out_abs.exists():
                    self._send_json(500, {"ok": False, "error": (res.stderr or res.stdout).strip()[-600:]})
                    return
                self._send_json(200, {"ok": True, "output": out_rel, "url": f"/api/assets/{out_rel}"})
                return

            if parsed.path == "/api/render/mp4":
                if state.render_job.get("status") == "running":
                    self._send_json(409, {"ok": False, "error": "Render already running"})
                    return
                render_url = body.get("renderUrl")
                selector = str(body.get("selector", "#renderRoot" if render_url else "#masterCanvas"))
                html_rel = str(body.get("htmlFile", "scene_render.html"))
                out_rel = str(body.get("outFile", "out/short_9x16.mp4"))
                resolution = str(body.get("resolution", "1080p"))
                try:
                    out_abs = _safe_resolve(state.project_dir, out_rel)
                    html_abs = None if render_url else _safe_resolve(state.project_dir, html_rel)
                except PermissionError as exc:
                    self._send_json(403, {"ok": False, "error": str(exc)})
                    return
                if render_url:
                    if not isinstance(render_url, str) or not _is_loopback_http_url(render_url):
                        self._send_json(400, {"ok": False, "error": "renderUrl must be a loopback http://127.0.0.1 or http://localhost URL"})
                        return
                elif not html_abs or not html_abs.exists():
                    self._send_json(404, {"ok": False, "error": f"Render HTML not found: {html_rel}"})
                    return

                proj = json.loads(state.project_file.read_text(encoding="utf-8"))
                aspect = str(proj.get("aspectRatio", "9:16"))
                width, height = resolve_render_dimensions(aspect, resolution)
                try:
                    fps = int(body.get("fps", proj.get("fps", 24)))
                    if fps < 12 or fps > 60:
                        raise ValueError("fps must be between 12 and 60")
                    gap_sec = float(proj.get("shotGapSec", 0.25))
                    shots = proj.get("shots", [])
                    computed_dur = sum(float(s.get("durationSec", 4.0)) for s in shots) + max(0, len(shots) - 1) * gap_sec
                    duration = float(body.get("duration", proj.get("totalDurationSec") or computed_dur))
                    if not math.isfinite(duration) or duration < 0.4 or duration > 600.0:
                        raise ValueError("duration must be finite and between 0.4 and 600 seconds")
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                audio_rel = proj.get("masterAudio")
                audio_abs = _safe_resolve(state.project_dir, audio_rel) if audio_rel else None

                def _run_render() -> None:
                    state.render_job = {"status": "running", "progress": f"Rendering {width}x{height}...", "output": None, "error": None}
                    state.publish("render-status", state.render_job)
                    cmd = [
                        sys.executable,
                        str(SCRIPT_DIR / "render_engine.py"),
                        "--out",
                        str(out_abs),
                        "--width",
                        str(width),
                        "--height",
                        str(height),
                        "--fps",
                        str(fps),
                        "--duration",
                        str(duration),
                        "--selector",
                        selector,
                    ]
                    if render_url:
                        cmd.extend(["--url", str(render_url)])
                    else:
                        cmd.extend(["--html", str(html_abs)])
                    if audio_abs and audio_abs.exists():
                        cmd.extend(["--audio", str(audio_abs)])
                    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_utf8_env())
                    if res.returncode == 0:
                        state.render_job = {
                            "status": "done",
                            "progress": "100%",
                            "output": out_rel,
                            "error": None,
                        }
                    else:
                        state.render_job = {
                            "status": "error",
                            "progress": "failed",
                            "output": None,
                            "error": (res.stderr or res.stdout).strip()[-600:],
                        }
                    state.publish("render-status", state.render_job)

                threading.Thread(target=_run_render, daemon=True).start()
                self._send_json(202, {"ok": True, "job": state.render_job})
                return

            self._send_json(404, {"ok": False, "error": f"Unknown POST endpoint: {parsed.path}"})

    return BridgeHandler


def main() -> int:
    parser = argparse.ArgumentParser(description="meGen Loopback Bridge Server (127.0.0.1)")
    parser.add_argument("--project-dir", default=".", help="Project folder containing project.json")
    parser.add_argument("--static-dir", default=None, help="Optional built meAnima dist/ folder to serve UI & ?render=1 on loopback")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Loopback port (default: 4173)")
    parser.add_argument("--init-demo", default=None, help="Scaffold demo project.json + scene_render.html and exit")
    args = parser.parse_args()

    if args.init_demo:
        p = init_demo_project(Path(args.init_demo))
        print(json.dumps({"ok": True, "project": str(p)}, ensure_ascii=False))
        return 0

    project_dir = Path(args.project_dir).resolve()
    if not (project_dir / "project.json").exists():
        raise FileNotFoundError(
            f"project.json not found in {project_dir}. Pass --init-demo <dir> to scaffold one."
        )

    static_dir = Path(args.static_dir).resolve() if args.static_dir else None
    state = StudioState(project_dir, static_dir=static_dir)
    state.start_watcher()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state))
    ui_note = f", static={state.static_dir}" if state.static_dir else ""
    print(f"[megen-skill-bridge] Listening on http://127.0.0.1:{args.port} (project={project_dir}{ui_note})")
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
