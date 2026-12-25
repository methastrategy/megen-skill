#!/usr/bin/env python3
"""
Pluggable Thai TTS & Audio-First Timeline Builder for /megen.

Providers:
  - edge   : Microsoft Edge neural TTS via `edge-tts` (optional install, zero API cost)
  - gemini : Gemini API CLI TTS (`gemini-api`) for expressive acting takes
  - wav    : Adopt existing user-provided WAV files in `audio/` (offline/deterministic)

Outputs per shot:
  - audio/<shot-id>.wav        (normalized 48kHz 16-bit mono PCM)
  - audio/<shot-id>.env.json   (24fps normalized RMS mouth-open envelope 0.0..1.0)
And combined master track:
  - audio/master_voice.wav
Updates `project.json` with exact measured `durationSec` (`durationSource: "audio"`).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

TARGET_SR = 48000
DEFAULT_EDGE_VOICE = "th-TH-NiwatNeural"
DEFAULT_SHOT_GAP_SEC = 0.25


def _get_ffmpeg_exe() -> str | None:
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def _safe_child(root: Path, rel_path: str) -> Path:
    root_resolved = root.resolve()
    target = (root_resolved / rel_path).resolve()
    if not target.is_relative_to(root_resolved):
        raise ValueError(f"Path escapes project root: {rel_path}")
    return target


def normalize_to_wav(src: Path, dst: Path, sample_rate: int = TARGET_SR) -> None:
    """Convert audio file to 48kHz 16-bit mono PCM WAV."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = _get_ffmpeg_exe()
    if ffmpeg:
        res = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(src),
                "-ac",
                "1",
                "-ar",
                str(sample_rate),
                "-c:a",
                "pcm_s16le",
                str(dst),
            ],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg normalize failed for {src}: {res.stderr.strip()}")
        return

    # Fallback when ffmpeg is absent: allow copying an already-compatible WAV directly.
    if src.suffix.lower() == ".wav":
        with wave.open(str(src), "rb") as w:
            if w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == sample_rate:
                if src.resolve() != dst.resolve():
                    shutil.copy2(src, dst)
                return
    raise RuntimeError(
        "FFmpeg/imageio-ffmpeg is required to normalize non-48kHz or non-WAV audio files."
    )


def compute_wav_metrics_and_envelope(wav_path: Path, fps: int = 24) -> tuple[float, list[float]]:
    """Measure exact duration (seconds) and compute normalized per-frame RMS mouth envelope."""
    with wave.open(str(wav_path), "rb") as w:
        sr = w.getframerate()
        channels = w.getnchannels()
        sampwidth = w.getsampwidth()
        nframes = w.getnframes()
        raw = w.readframes(nframes)

    if sr <= 0 or nframes == 0:
        return 0.0, [0.0]

    duration = nframes / float(sr)
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got sampwidth={sampwidth} in {wav_path}")

    total_samples = nframes * channels
    samples = struct.unpack(f"<{total_samples}h", raw)
    if channels > 1:
        mono = [
            sum(samples[i : i + channels]) / float(channels)
            for i in range(0, total_samples, channels)
        ]
    else:
        mono = samples

    frame_count = max(1, int(math.ceil(duration * fps)))
    samples_per_frame = max(1, sr // fps)
    rms_values: list[float] = []
    for f_idx in range(frame_count):
        start = f_idx * samples_per_frame
        end = min(len(mono), start + samples_per_frame)
        if start >= end:
            rms_values.append(0.0)
            continue
        window = mono[start:end]
        mean_sq = sum(float(s) * float(s) for s in window) / float(len(window))
        rms = math.sqrt(mean_sq) / 32768.0
        rms_values.append(rms)

    peak = max(rms_values) if rms_values else 0.0
    if peak > 1e-6:
        envelope = [round(min(1.0, max(0.0, (v / peak) ** 0.75)), 4) for v in rms_values]
    else:
        envelope = [0.0 for _ in rms_values]

    return round(duration, 4), envelope


def _synthesize_edge_tts(text: str, voice_id: str, out_mp3: Path) -> str:
    """Synthesize via edge-tts (IPv4 preferred on Windows). Returns actual voice label used."""
    if importlib.util.find_spec("edge_tts") is not None:
        import re
        import socket
        import time
        import edge_tts  # type: ignore

        cleaned_text = re.sub(r"\.{2,}|…", " ", text)
        cleaned_text = re.sub(r"\s+", " ", cleaned_text).strip() or text

        async def _save(use_voice: str, use_text: str, force_ipv4: bool, pitch: str = "+0Hz", rate: str = "+0%") -> None:
            connector = None
            if force_ipv4 and importlib.util.find_spec("aiohttp") is not None:
                import aiohttp  # type: ignore

                connector = aiohttp.TCPConnector(family=socket.AF_INET)
            try:
                kwargs: dict[str, Any] = {"text": use_text, "voice": use_voice, "pitch": pitch, "rate": rate}
                if connector is not None:
                    kwargs["connector"] = connector
                communicate = edge_tts.Communicate(**kwargs)
                await communicate.save(str(out_mp3))
            finally:
                if connector is not None:
                    await connector.close()

        # Retry requested voice with IPv4 first (handles WinError 64 + intermittent Edge 1006 closes)
        attempts = [
            (voice_id, cleaned_text, True, "+0Hz", "+0%"),
            (voice_id, cleaned_text.replace("!", " "), True, "+0Hz", "+0%"),
            (voice_id, re.sub(r"[!?\"'“”‘’]+", " ", cleaned_text).strip() or cleaned_text, True, "+0Hz", "+0%"),
            (voice_id, cleaned_text, True, "+0Hz", "+0%"),
            (voice_id, cleaned_text, True, "+0Hz", "+0%"),
            (voice_id, cleaned_text, False, "+0Hz", "+0%"),
        ]
        # Transparent secondary fallback for th-TH-PremwadeeNeural outages (clearly tagged in output)
        if voice_id == "th-TH-PremwadeeNeural":
            attempts.append(("th-TH-NiwatNeural", cleaned_text, True, "+28Hz", "+4%"))

        last_err: Exception | None = None
        for idx, (use_voice, use_text, force_ipv4, pitch, rate) in enumerate(attempts):
            try:
                if idx > 0:
                    time.sleep(min(2.0, 0.45 * idx))
                asyncio.run(_save(use_voice, use_text, force_ipv4, pitch=pitch, rate=rate))
                if out_mp3.exists() and out_mp3.stat().st_size > 0:
                    if use_voice != voice_id:
                        print(
                            f"[tts_bridge] WARN: {voice_id} unavailable (1006); used pitch-shifted {use_voice} ({pitch})",
                            file=sys.stderr,
                        )
                        return f"{use_voice}(fallback:{pitch})"
                    return use_voice
                last_err = RuntimeError(f"edge_tts produced empty output for voice={use_voice}")
            except TypeError:
                asyncio.run(_save(use_voice, use_text, False, pitch=pitch, rate=rate))
                if out_mp3.exists() and out_mp3.stat().st_size > 0:
                    return use_voice
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"edge_tts failed for voice={voice_id}: {last_err}")

    if shutil.which("edge-tts") is None:
        raise RuntimeError(
            "Provider 'edge' requires edge-tts (`pip install edge-tts`). "
            "Alternatively use `--provider gemini` or `--provider wav`."
        )
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    res = subprocess.run(
        ["edge-tts", "--voice", voice_id, "--text", text, "--write-media", str(out_mp3)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if res.returncode != 0 or not out_mp3.exists():
        raise RuntimeError(f"edge-tts failed: {res.stderr.strip() or res.stdout.strip()}")
    return voice_id


def _synthesize_gemini_tts(text: str, voice_id: str, out_audio: Path) -> None:
    if shutil.which("gemini-api") is None:
        raise RuntimeError(
            "Provider 'gemini' requires the `gemini-api` CLI on PATH. "
            "Alternatively use `--provider edge` or `--provider wav`."
        )
    cmd = ["gemini-api", "tts", "--text", text, "--voice", voice_id, "--out", str(out_audio)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0 or not out_audio.exists():
        raise RuntimeError(f"gemini-api tts failed: {res.stderr.strip() or res.stdout.strip()}")


def concat_master_wav(shot_wavs: list[tuple[Path, float]], out_master: Path, sample_rate: int = TARGET_SR) -> float:
    """Concatenate normalized mono 16-bit PCM WAVs with explicit trailing gaps."""
    out_master.parent.mkdir(parents=True, exist_ok=True)
    total_frames = 0
    with wave.open(str(out_master), "wb") as dst:
        dst.setnchannels(1)
        dst.setsampwidth(2)
        dst.setframerate(sample_rate)
        for wav_path, gap_sec in shot_wavs:
            with wave.open(str(wav_path), "rb") as src:
                if src.getnchannels() != 1 or src.getsampwidth() != 2 or src.getframerate() != sample_rate:
                    raise ValueError(f"Unnormalized WAV passed to concat: {wav_path}")
                frames = src.readframes(src.getnframes())
                dst.writeframes(frames)
                total_frames += src.getnframes()
            gap_frames = max(0, int(round(gap_sec * sample_rate)))
            if gap_frames > 0:
                dst.writeframes(b"\x00\x00" * gap_frames)
                total_frames += gap_frames
    return round(total_frames / float(sample_rate), 4)


def run_tts_pipeline(
    project_path: Path,
    provider: str | None = "auto",
    voice_id: str | None = None,
    shot_filter: str | None = None,
    gap_sec: float | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    project_path = project_path.resolve()
    project_root = project_path.parent
    data = json.loads(project_path.read_text(encoding="utf-8"))
    fps = int(data.get("fps", 24))
    effective_gap = float(
        gap_sec
        if gap_sec is not None
        else data.get("shotGapSec", DEFAULT_SHOT_GAP_SEC)
    )
    effective_gap = max(0.0, min(3.0, effective_gap))
    shots: list[dict[str, Any]] = data.get("shots", [])
    if not shots:
        raise ValueError("project.json contains no shots.")

    processed: list[dict[str, Any]] = []
    master_inputs: list[tuple[Path, float]] = []

    for idx, shot in enumerate(shots):
        shot_id = str(shot.get("id") or f"shot-{idx + 1:02d}")
        text = str(shot.get("subtitleTh") or shot.get("text") or "").strip()
        voice_cfg = shot.setdefault("voice", {})
        if not provider or provider == "auto":
            active_provider = str(voice_cfg.get("provider") or "edge")
        else:
            active_provider = provider
        active_voice = voice_id if voice_id else str(voice_cfg.get("voiceId") or DEFAULT_EDGE_VOICE)

        rel_wav = str(voice_cfg.get("audioFile") or f"audio/{shot_id}.wav")
        rel_env = str(voice_cfg.get("envelopeFile") or f"audio/{shot_id}.env.json")
        wav_abs = _safe_child(project_root, rel_wav)
        env_abs = _safe_child(project_root, rel_env)

        should_generate = shot_filter is None or shot_filter == shot_id
        if should_generate and not dry_run:
            actual_voice = active_voice
            if active_provider == "wav":
                if not wav_abs.exists():
                    raise FileNotFoundError(
                        f"WAV provider requested but missing file: {wav_abs}"
                    )
                if wav_abs.suffix.lower() != ".wav":
                    target_wav = wav_abs.with_suffix(".wav")
                    normalize_to_wav(wav_abs, target_wav)
                    wav_abs = target_wav
                    rel_wav = str(Path(rel_wav).with_suffix(".wav")).replace("\\", "/")
                else:
                    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                        tmp_path = Path(tmp.name)
                    try:
                        normalize_to_wav(wav_abs, tmp_path)
                        shutil.move(str(tmp_path), str(wav_abs))
                    finally:
                        if tmp_path.exists():
                            tmp_path.unlink(missing_ok=True)
            elif active_provider == "edge":
                if not text:
                    raise ValueError(f"Shot '{shot_id}' has empty subtitleTh/text for TTS.")
                with tempfile.TemporaryDirectory() as td:
                    raw_mp3 = Path(td) / f"{shot_id}.mp3"
                    actual_voice = _synthesize_edge_tts(text, active_voice, raw_mp3)
                    normalize_to_wav(raw_mp3, wav_abs)
            elif active_provider == "gemini":
                if not text:
                    raise ValueError(f"Shot '{shot_id}' has empty subtitleTh/text for TTS.")
                with tempfile.TemporaryDirectory() as td:
                    raw_out = Path(td) / f"{shot_id}.wav"
                    _synthesize_gemini_tts(text, active_voice, raw_out)
                    normalize_to_wav(raw_out, wav_abs)
            else:
                raise ValueError(f"Unsupported TTS provider: {active_provider}")

            duration_sec, envelope = compute_wav_metrics_and_envelope(wav_abs, fps=fps)
            env_abs.parent.mkdir(parents=True, exist_ok=True)
            env_abs.write_text(
                json.dumps(
                    {
                        "shotId": shot_id,
                        "fps": fps,
                        "durationSec": duration_sec,
                        "values": envelope,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            voice_cfg["provider"] = active_provider
            voice_cfg["voiceId"] = active_voice
            voice_cfg["audioFile"] = rel_wav.replace("\\", "/")
            voice_cfg["envelopeFile"] = rel_env.replace("\\", "/")
            shot["durationSec"] = duration_sec
            shot["durationSource"] = "audio"
            processed.append(
                {
                    "shotId": shot_id,
                    "provider": active_provider,
                    "voiceId": active_voice,
                    "actualVoice": actual_voice,
                    "durationSec": duration_sec,
                    "envelopeFrames": len(envelope),
                    "audioFile": voice_cfg["audioFile"],
                }
            )
        elif should_generate and dry_run:
            processed.append(
                {
                    "shotId": shot_id,
                    "provider": active_provider,
                    "voiceId": active_voice,
                    "textLen": len(text),
                    "dryRun": True,
                }
            )

        if not dry_run and wav_abs.exists():
            is_last = idx == len(shots) - 1
            master_inputs.append((wav_abs, 0.0 if is_last else effective_gap))

    master_duration = 0.0
    master_rel = "audio/master_voice.wav"
    mix_info: dict[str, Any] | None = None
    if not dry_run and master_inputs:
        voice_abs = _safe_child(project_root, master_rel)
        master_duration = concat_master_wav(master_inputs, voice_abs)
        audio_cfg = data.get("audio") if isinstance(data.get("audio"), dict) else {}
        bgm_mood = str(audio_cfg.get("bgmMood") or "none")
        has_sfx = any(str(s.get("sfxCue") or "none") not in ("", "none") for s in shots)
        data["shotGapSec"] = round(effective_gap, 4)
        data["totalDurationSec"] = master_duration

        if bgm_mood != "none" or has_sfx:
            from sfx_bgm_synth import mix_master_audio  # type: ignore

            mix_rel = "audio/master_mix.wav"
            mix_abs = _safe_child(project_root, mix_rel)
            mix_info = mix_master_audio(data, voice_abs, mix_abs, sr=TARGET_SR)
            master_rel = mix_rel
            data["masterAudio"] = mix_rel
            if mix_info.get("durationSec"):
                master_duration = float(mix_info["durationSec"])
                data["totalDurationSec"] = master_duration
        else:
            data["masterAudio"] = master_rel

        project_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    return {
        "ok": True,
        "project": str(project_path),
        "fps": fps,
        "shotGapSec": round(effective_gap, 4),
        "processed": processed,
        "masterAudio": master_rel if master_inputs else None,
        "totalDurationSec": master_duration,
        "mix": mix_info,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Pluggable Thai TTS & Envelope Builder for /megen")
    parser.add_argument("--project", required=True, help="Path to project.json")
    parser.add_argument(
        "--provider",
        choices=["auto", "edge", "gemini", "wav"],
        default="auto",
        help="TTS backend provider ('auto' respects each shot's voice.provider)",
    )
    parser.add_argument("--voice", default=None, help="Voice ID override (omit to respect per-shot voices)")
    parser.add_argument("--shot", default=None, help="Process only one shot ID")
    parser.add_argument("--gap", type=float, default=None, help="Silence gap between shots (sec; defaults to project.json shotGapSec or 0.25)")
    parser.add_argument("--dry-run", action="store_true", help="Validate inputs without running TTS/ffmpeg")
    args = parser.parse_args()

    result = run_tts_pipeline(
        project_path=Path(args.project),
        provider=args.provider,
        voice_id=args.voice,
        shot_filter=args.shot,
        gap_sec=args.gap,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
