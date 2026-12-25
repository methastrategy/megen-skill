#!/usr/bin/env python3
"""Unit tests for meGen Studio Python backend (SFX/BGM synth, multi-voice TTS routing, asset upload security)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import sfx_bgm_synth
import studio_server
import tts_bridge


VALID_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestSfxBgmSynth(unittest.TestCase):
    def test_all_bgm_moods_produce_finite_stereo_energy(self) -> None:
        for mood in ("horror-drone", "comedy-upbeat", "mystery-lofi"):
            arr = sfx_bgm_synth.generate_bgm(mood, 2.5)
            self.assertEqual(arr.ndim, 2)
            self.assertEqual(arr.shape[1], 2)
            self.assertEqual(arr.shape[0], int(round(2.5 * sfx_bgm_synth.TARGET_SR)))
            self.assertTrue(np.all(np.isfinite(arr)))
            rms = float(np.sqrt(np.mean(arr * arr)))
            self.assertGreater(rms, 0.005, f"BGM mood {mood} is unexpectedly silent (rms={rms})")
            self.assertLessEqual(float(np.max(np.abs(arr))), 1.0)

        silent = sfx_bgm_synth.generate_bgm("none", 1.0)
        self.assertEqual(float(np.max(np.abs(silent))), 0.0)

    def test_all_sfx_cues_produce_finite_stereo_energy(self) -> None:
        for cue in ("door-knock", "phone-buzz", "sting-hit", "heartbeat", "whoosh", "comedy-boing"):
            arr = sfx_bgm_synth.generate_sfx(cue)
            self.assertEqual(arr.ndim, 2)
            self.assertEqual(arr.shape[1], 2)
            self.assertGreater(len(arr), 1000)
            self.assertTrue(np.all(np.isfinite(arr)))
            rms = float(np.sqrt(np.mean(arr * arr)))
            self.assertGreater(rms, 0.005, f"SFX cue {cue} is unexpectedly silent (rms={rms})")
            self.assertLessEqual(float(np.max(np.abs(arr))), 1.0)

        empty = sfx_bgm_synth.generate_sfx("none")
        self.assertEqual(len(empty), 0)

    def test_mix_master_audio_combines_voice_bgm_and_sfx(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            voice_path = root / "voice.wav"
            out_path = root / "master_mix.wav"
            # Create a 3.0s 48kHz mono tone standing in for voice
            sr = sfx_bgm_synth.TARGET_SR
            t = np.arange(sr * 3, dtype=np.float64) / float(sr)
            tone = (np.sin(2.0 * np.pi * 220.0 * t) * 0.2 * 32767.0).astype("<i2")
            with wave.open(str(voice_path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(tone.tobytes())

            proj = {
                "shotGapSec": 0.25,
                "audio": {"bgmMood": "horror-drone", "bgmVolume": 0.3, "sfxVolume": 0.7},
                "shots": [
                    {"id": "shot-01", "durationSec": 1.4, "sfxCue": "phone-buzz"},
                    {"id": "shot-02", "durationSec": 1.35, "sfxCue": "door-knock"},
                ],
            }
            res = sfx_bgm_synth.mix_master_audio(proj, voice_path, out_path)
            self.assertTrue(res["ok"])
            self.assertEqual(res["sfxCount"], 2)
            self.assertGreater(res["rms"], 0.01)
            self.assertAlmostEqual(res["durationSec"], 3.0, delta=0.05)
            with wave.open(str(out_path), "rb") as w:
                self.assertEqual(w.getnchannels(), 2)
                self.assertEqual(w.getframerate(), sr)


class TestTtsBridgeMultiVoice(unittest.TestCase):
    def test_respects_per_shot_voices_in_auto_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_path = Path(td) / "project.json"
            proj = {
                "fps": 24,
                "shotGapSec": 0.25,
                "shots": [
                    {
                        "id": "shot-01",
                        "durationSec": 3.0,
                        "subtitleTh": "นนท์พูด",
                        "voice": {"provider": "edge", "voiceId": "th-TH-NiwatNeural"},
                    },
                    {
                        "id": "shot-02",
                        "durationSec": 3.0,
                        "subtitleTh": "เมย์ตอบ",
                        "voice": {"provider": "edge", "voiceId": "th-TH-PremwadeeNeural"},
                    },
                ],
            }
            proj_path.write_text(json.dumps(proj, ensure_ascii=False), encoding="utf-8")
            res = tts_bridge.run_tts_pipeline(proj_path, provider="auto", voice_id=None, dry_run=True)
            voices = [p["voiceId"] for p in res["processed"]]
            self.assertEqual(voices, ["th-TH-NiwatNeural", "th-TH-PremwadeeNeural"])

    def test_wav_pipeline_auto_mixes_when_bgm_present(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            audio_dir = root / "audio"
            audio_dir.mkdir()
            sr = tts_bridge.TARGET_SR
            t = np.arange(sr, dtype=np.float64) / float(sr)
            pcm = (np.sin(2.0 * np.pi * 300.0 * t) * 0.25 * 32767.0).astype("<i2")
            for name in ("shot-01.wav", "shot-02.wav"):
                with wave.open(str(audio_dir / name), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(sr)
                    w.writeframes(pcm.tobytes())
            proj_path = root / "project.json"
            proj = {
                "fps": 24,
                "shotGapSec": 0.2,
                "audio": {"bgmMood": "mystery-lofi", "bgmVolume": 0.25, "sfxVolume": 0.6},
                "shots": [
                    {
                        "id": "shot-01",
                        "durationSec": 1.0,
                        "subtitleTh": "หนึ่ง",
                        "sfxCue": "whoosh",
                        "voice": {"provider": "wav", "voiceId": "local", "audioFile": "audio/shot-01.wav", "envelopeFile": "audio/shot-01.env.json"},
                    },
                    {
                        "id": "shot-02",
                        "durationSec": 1.0,
                        "subtitleTh": "สอง",
                        "sfxCue": "none",
                        "voice": {"provider": "wav", "voiceId": "local", "audioFile": "audio/shot-02.wav", "envelopeFile": "audio/shot-02.env.json"},
                    },
                ],
            }
            proj_path.write_text(json.dumps(proj, ensure_ascii=False), encoding="utf-8")
            res = tts_bridge.run_tts_pipeline(proj_path, provider="auto", voice_id=None)
            self.assertEqual(res["masterAudio"], "audio/master_mix.wav")
            self.assertTrue((root / "audio" / "master_mix.wav").exists())
            saved = json.loads(proj_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["masterAudio"], "audio/master_mix.wav")


class TestStudioServerSecurity(unittest.TestCase):
    def test_upload_confinement_and_magic_byte_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Valid PNG succeeds strictly inside assets/
            res = studio_server.save_uploaded_image(root, "../../evil name!.png", VALID_PNG_BYTES)
            self.assertTrue(res["ok"])
            self.assertTrue(res["path"].startswith("assets/"))
            saved_file = (root / res["path"]).resolve()
            self.assertTrue(saved_file.is_relative_to((root / "assets").resolve()))
            self.assertTrue(saved_file.exists())

            # Fake PNG rejected
            with self.assertRaises(ValueError):
                studio_server.save_uploaded_image(root, "fake.png", b"not an image at all")

    def test_audio_upload_confinement_and_magic_byte_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(48000)
                w.writeframes(b"\x00\x00" * 100)
            wav_bytes = buf.getvalue()
            res = studio_server.save_uploaded_audio(root, "../../evil!.wav", wav_bytes, shot_id="shot-01")
            self.assertTrue(res["ok"])
            self.assertTrue(res["path"].startswith("audio/shot-01_"))
            saved = (root / res["path"]).resolve()
            self.assertTrue(saved.is_relative_to((root / "audio").resolve()))
            self.assertTrue(saved.exists())

            with self.assertRaises(ValueError):
                studio_server.save_uploaded_audio(root, "bad.wav", b"not a wav file")
            with self.assertRaises(ValueError):
                studio_server.save_uploaded_audio(root, "bad.exe", wav_bytes)

    def test_static_dir_serves_ui_and_blocks_traversal_and_mcp_rpc(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj_dir = root / "proj"
            dist_dir = root / "dist"
            studio_server.init_demo_project(proj_dir)
            dist_dir.mkdir()
            (dist_dir / "index.html").write_text("<html><body>meAnima</body></html>", encoding="utf-8")
            (root / "secret.txt").write_text("NOPE", encoding="utf-8")

            state = studio_server.StudioState(proj_dir, static_dir=dist_dir)
            server = ThreadingHTTPServer(("127.0.0.1", 0), studio_server.make_handler(state))
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(f"{base}/") as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn(b"meAnima", r.read())

                with urllib.request.urlopen(f"{base}/api/health") as r:
                    health = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(health["servesUi"])

                # Path traversal must be blocked
                req = urllib.request.Request(f"{base}/..%2Fsecret.txt")
                try:
                    urllib.request.urlopen(req)
                    self.fail("Expected HTTP 403/404 for traversal")
                except urllib.error.HTTPError as exc:
                    self.assertIn(exc.code, (403, 404))

                # MCP wrapper JSON-RPC initialize / tools/list / tools/call
                import megen_skill_mcp

                init_resp = megen_skill_mcp.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, bridge_url=base)
                self.assertEqual(init_resp["result"]["serverInfo"]["name"], "megen-skill-mcp")
                list_resp = megen_skill_mcp.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, bridge_url=base)
                names = [tool["name"] for tool in list_resp["result"]["tools"]]
                self.assertIn("megen_health", names)
                self.assertIn("megen_upload_audio", names)
                self.assertIn("megen_render_mp4", names)
                call_resp = megen_skill_mcp.handle_rpc(
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "megen_health", "arguments": {}}},
                    bridge_url=base,
                )
                payload = json.loads(call_resp["result"]["content"][0]["text"])
                self.assertTrue(payload["ok"])
                self.assertTrue(payload["servesUi"])

                # Upload audio via MCP tool
                wav_tmp = root / "sample.wav"
                with wave.open(str(wav_tmp), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(48000)
                    w.writeframes(b"\x00\x00" * 480)
                aud_resp = megen_skill_mcp.handle_rpc(
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {"name": "megen_upload_audio", "arguments": {"filePath": str(wav_tmp), "shotId": "shot-01"}},
                    },
                    bridge_url=base,
                )
                aud_payload = json.loads(aud_resp["result"]["content"][0]["text"])
                self.assertTrue(aud_payload["ok"])
                self.assertTrue(aud_payload["path"].startswith("audio/shot-01_"))

                # Non-loopback Host header rejected (DNS-rebinding guard) + nosniff present
                with urllib.request.urlopen(f"{base}/api/health") as r:
                    self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
                evil_req = urllib.request.Request(f"{base}/api/health", headers={"Host": "evil.example:4173"})
                try:
                    urllib.request.urlopen(evil_req)
                    self.fail("Expected HTTP 403 for non-loopback Host")
                except urllib.error.HTTPError as exc:
                    self.assertEqual(exc.code, 403)
                    exc.close()

                # Invalid render bounds rejected (400)
                bad_render = urllib.request.Request(
                    f"{base}/api/render/mp4",
                    data=json.dumps({"duration": -5, "fps": 24}).encode("utf-8"),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                try:
                    urllib.request.urlopen(bad_render)
                    self.fail("Expected HTTP 400 for invalid duration")
                except urllib.error.HTTPError as exc:
                    self.assertEqual(exc.code, 400)
                    exc.close()

                # DEMO_PROJECT v1.1 schema check
                demo = json.loads((proj_dir / "project.json").read_text(encoding="utf-8"))
                self.assertEqual(demo["schemaVersion"], "1.1")
                self.assertEqual(len(demo["actors"]), 2)
                self.assertEqual(demo["actors"][1]["hairStyle"], "long")
                self.assertIn("audio", demo)
                self.assertIn("publishMeta", demo)
            finally:
                state.stop()
                server.shutdown()
                server.server_close()

    def test_mp3_upload_normalizes_to_wav_extension(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            audio_dir = root / "audio"
            audio_dir.mkdir()
            # Generate a short real MP3 using imageio_ffmpeg so normalization executes end-to-end
            import subprocess

            ff = tts_bridge._get_ffmpeg_exe()
            self.assertIsNotNone(ff)
            src_wav = audio_dir / "src.wav"
            src_mp3 = audio_dir / "shot-01_test.mp3"
            sr = tts_bridge.TARGET_SR
            t = np.arange(sr // 2, dtype=np.float64) / float(sr)
            pcm = (np.sin(2.0 * np.pi * 440.0 * t) * 0.2 * 32767.0).astype("<i2")
            with wave.open(str(src_wav), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(pcm.tobytes())
            subprocess.run([ff, "-y", "-i", str(src_wav), "-c:a", "libmp3lame", str(src_mp3)], check=True, capture_output=True)

            proj_path = root / "project.json"
            proj = {
                "fps": 24,
                "shotGapSec": 0.2,
                "shots": [
                    {
                        "id": "shot-01",
                        "durationSec": 1.0,
                        "subtitleTh": "ทดสอบ",
                        "voice": {"provider": "wav", "voiceId": "local", "audioFile": "audio/shot-01_test.mp3", "envelopeFile": "audio/shot-01.env.json"},
                    }
                ],
            }
            proj_path.write_text(json.dumps(proj, ensure_ascii=False), encoding="utf-8")
            res = tts_bridge.run_tts_pipeline(proj_path, provider="wav", shot_filter="shot-01")
            self.assertTrue(res["processed"][0]["audioFile"].endswith(".wav"))
            self.assertTrue((root / res["processed"][0]["audioFile"]).exists())
            saved = json.loads(proj_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["shots"][0]["voice"]["audioFile"].endswith(".wav"))

            # Disallowed extension rejected
            with self.assertRaises(ValueError):
                studio_server.save_uploaded_image(root, "script.html", VALID_PNG_BYTES)

            # Empty bytes rejected
            with self.assertRaises(ValueError):
                studio_server.save_uploaded_image(root, "empty.png", b"")

    def test_render_dimensions_default_full_hd(self) -> None:
        self.assertEqual(studio_server.resolve_render_dimensions("9:16"), (1080, 1920))
        self.assertEqual(studio_server.resolve_render_dimensions("16:9"), (1920, 1080))
        self.assertEqual(studio_server.resolve_render_dimensions("9:16", "720p"), (720, 1280))
        self.assertEqual(studio_server.resolve_render_dimensions("16:9", "720p"), (1280, 720))

    def test_merge_project_locks_scoped_by_project_id(self) -> None:
        existing = {
            "projectId": "guest-floor-18",
            "shots": [
                {
                    "id": "shot-01",
                    "camera": {"pos": [-0.34, 1.5, 2.55], "target": [-0.52, 1.24, 0.06], "fov": 42},
                    "cameraLockedByUser": True,
                }
            ],
        }
        # Same projectId preserves locked camera
        same_incoming = {
            "projectId": "guest-floor-18",
            "shots": [
                {
                    "id": "shot-01",
                    "camera": {"pos": [0.0, 1.5, 4.5], "target": [0.0, 1.2, 0.0], "fov": 46},
                    "cameraLockedByUser": False,
                }
            ],
        }
        merged_same = studio_server.merge_project_preserving_locks(existing, same_incoming)
        self.assertEqual(merged_same["shots"][0]["camera"]["pos"], [-0.34, 1.5, 2.55])
        self.assertTrue(merged_same["shots"][0]["cameraLockedByUser"])

        # Different projectId MUST NOT inherit old project's locked camera
        other_incoming = {
            "projectId": "abandoned-tower-facts",
            "shots": [
                {
                    "id": "shot-01",
                    "camera": {"pos": [0.35, 1.52, 2.2], "target": [0.0, 1.32, 0.0], "fov": 38},
                    "cameraLockedByUser": False,
                }
            ],
        }
        merged_other = studio_server.merge_project_preserving_locks(existing, other_incoming)
        self.assertEqual(merged_other["shots"][0]["camera"]["pos"], [0.35, 1.52, 2.2])
        self.assertFalse(merged_other["shots"][0]["cameraLockedByUser"])


if __name__ == "__main__":
    unittest.main()
