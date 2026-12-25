#!/usr/bin/env python3
"""
Procedural Copyright-Safe SFX & BGM Synthesizer + Master Mixer for /megen-skill.

100% original deterministic waveforms via numpy + scipy DSP:
  - Zero third-party samples -> zero YouTube Content ID / TikTok copyright strikes
  - BGM Moods: horror-drone, comedy-upbeat, mystery-lofi, none
  - SFX Cues: door-knock, phone-buzz, sting-hit, heartbeat, whoosh, comedy-boing, none
  - Master Mix: voice + shot-aligned SFX + speech-ducked BGM + FFmpeg loudnorm (-14 LUFS)
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np
from scipy.signal import butter, sosfilt

TARGET_SR = 48000
VALID_BGM_MOODS = ("none", "horror-drone", "comedy-upbeat", "mystery-lofi")
VALID_SFX_CUES = (
    "none",
    "door-knock",
    "phone-buzz",
    "sting-hit",
    "heartbeat",
    "whoosh",
    "comedy-boing",
)


def _get_ffmpeg_exe() -> str | None:
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def _butter_filter(x: np.ndarray, cutoff: float | tuple[float, float], btype: str, sr: int = TARGET_SR, order: int = 3) -> np.ndarray:
    nyq = sr * 0.5
    if isinstance(cutoff, tuple):
        wn = [max(10.0, min(nyq * 0.95, cutoff[0])) / nyq, max(15.0, min(nyq * 0.98, cutoff[1])) / nyq]
        if wn[0] >= wn[1]:
            wn[1] = min(0.99, wn[0] + 0.05)
    else:
        wn = max(10.0, min(nyq * 0.95, cutoff)) / nyq
    sos = butter(order, wn, btype=btype, output="sos")
    return sosfilt(sos, x, axis=0)


def _soft_clip(x: np.ndarray, drive: float = 1.0) -> np.ndarray:
    return np.tanh(x * drive)


def _stereo(mono: np.ndarray, pan: float = 0.0) -> np.ndarray:
    pan_c = max(-1.0, min(1.0, pan))
    ang = (pan_c + 1.0) * math.pi * 0.25
    return np.stack([mono * math.cos(ang) * 1.4142, mono * math.sin(ang) * 1.4142], axis=1)


def _add_hall_tail(sig: np.ndarray, sr: int = TARGET_SR, decay: float = 0.34) -> np.ndarray:
    out = sig.astype(np.float64).copy()
    delays_ms = (37, 79, 131, 197)
    gains = (decay, decay * 0.72, decay * 0.48, decay * 0.28)
    for d_ms, g in zip(delays_ms, gains):
        d = int(sr * d_ms / 1000.0)
        if 0 < d < len(out):
            out[d:, 0] += out[:-d, 1] * g
            out[d:, 1] += out[:-d, 0] * g * 0.92
    return out


def _apply_fades(sig: np.ndarray, fade_in_s: float = 0.02, fade_out_s: float = 0.08, sr: int = TARGET_SR) -> np.ndarray:
    n = len(sig)
    if n == 0:
        return sig
    out = sig.copy()
    fi = min(n, max(1, int(fade_in_s * sr)))
    fo = min(n, max(1, int(fade_out_s * sr)))
    ramp_in = np.linspace(0.0, 1.0, fi)[:, None]
    ramp_out = np.linspace(1.0, 0.0, fo)[:, None]
    out[:fi] *= ramp_in
    out[-fo:] *= ramp_out
    return out


def generate_bgm(mood: str, duration_sec: float, sr: int = TARGET_SR) -> np.ndarray:
    """Synthesize deterministic copyright-safe stereo BGM array (n, 2) float64."""
    n = max(1, int(round(duration_sec * sr)))
    if not mood or mood == "none":
        return np.zeros((n, 2), dtype=np.float64)

    t = np.arange(n, dtype=np.float64) / float(sr)
    rng = np.random.default_rng(18042026)

    if mood == "horror-drone":
        # Dark sub-bass beating drone (A1 55Hz + minor-second tension + eerie glass shimmer)
        lfo1 = 0.55 + 0.45 * np.sin(2.0 * np.pi * 0.11 * t)
        lfo2 = 0.5 + 0.5 * np.sin(2.0 * np.pi * 0.07 * t + 1.2)
        sub = (
            np.sin(2.0 * np.pi * 55.0 * t) * 0.48
            + np.sin(2.0 * np.pi * 55.42 * t) * 0.36
            + np.sin(2.0 * np.pi * 82.41 * t) * 0.20 * lfo1
        )
        tension_l = np.sin(2.0 * np.pi * 116.54 * t + 0.25 * np.sin(2.0 * np.pi * 0.21 * t)) * 0.13 * lfo2
        tension_r = np.sin(2.0 * np.pi * 117.12 * t + 0.25 * np.cos(2.0 * np.pi * 0.19 * t)) * 0.13 * lfo2
        noise = rng.normal(0.0, 1.0, n)
        rumble = _butter_filter(noise, (45.0, 210.0), "bandpass", sr=sr, order=2) * 0.18
        shimmer = (
            np.sin(2.0 * np.pi * 880.0 * t) * 0.03
            + np.sin(2.0 * np.pi * 932.33 * t) * 0.025
        ) * (0.2 + 0.8 * np.power(np.maximum(0.0, np.sin(2.0 * np.pi * 0.09 * t + 0.4)), 2.0))
        left = _soft_clip(sub * 0.72 + tension_l + rumble + shimmer * 0.8, 1.15)
        right = _soft_clip(sub * 0.72 + tension_r + rumble * 0.92 + shimmer * 1.1, 1.15)
        out = np.stack([left, right], axis=1)
        out = _butter_filter(out, 2400.0, "lowpass", sr=sr, order=2)
        out = _apply_fades(out, 0.25, 0.45, sr=sr)
        return np.clip(out * 0.65, -0.95, 0.95)

    if mood == "comedy-upbeat":
        # Cheerful plucked marimba + bouncy bass in C major at 118 BPM
        bpm = 118.0
        beat = 60.0 / bpm
        eighth = beat * 0.5
        out = np.zeros((n, 2), dtype=np.float64)
        bass_notes = [130.81, 196.00, 146.83, 196.00, 164.81, 196.00, 130.81, 164.81]
        mel_notes = [523.25, 659.25, 587.33, 783.99, 659.25, 523.25, 440.00, 587.33, 659.25, 783.99, 880.00, 783.99]

        total_steps = int(math.ceil(duration_sec / eighth))
        for step in range(total_steps):
            start = int(round(step * eighth * sr))
            if start >= n:
                break
            # Bouncy bass on quarter beats
            if step % 2 == 0:
                bf = bass_notes[(step // 2) % len(bass_notes)]
                blen = min(int(0.24 * sr), n - start)
                bt = np.arange(blen, dtype=np.float64) / float(sr)
                bwave = (np.sin(2.0 * np.pi * bf * bt) + 0.28 * np.sin(4.0 * np.pi * bf * bt)) * np.exp(-9.5 * bt)
                out[start : start + blen] += _stereo(bwave * 0.34, 0.0)
            # Light marimba pluck pattern
            if step % 8 not in (3, 7):
                mf = mel_notes[step % len(mel_notes)]
                mlen = min(int(0.18 * sr), n - start)
                mt = np.arange(mlen, dtype=np.float64) / float(sr)
                mwave = (np.sin(2.0 * np.pi * mf * mt) + 0.3 * np.sin(2.0 * np.pi * mf * 2.0 * mt) * np.exp(-24.0 * mt)) * np.exp(-14.0 * mt)
                pan = -0.32 if step % 2 == 0 else 0.32
                out[start : start + mlen] += _stereo(mwave * 0.24, pan)
            # Soft shaker tick
            slen = min(int(0.035 * sr), n - start)
            st = np.arange(slen, dtype=np.float64) / float(sr)
            shake = _butter_filter(rng.normal(0.0, 1.0, slen), 4200.0, "highpass", sr=sr, order=2) * np.exp(-85.0 * st) * 0.055
            out[start : start + slen] += _stereo(shake, 0.22 if step % 2 else -0.22)

        out = _add_hall_tail(out, sr=sr, decay=0.16)
        out = _apply_fades(out, 0.12, 0.35, sr=sr)
        return np.clip(out * 0.72, -0.95, 0.95)

    if mood == "mystery-lofi":
        # Warm minor-9th chord pad progression (Dm9 -> Bbmaj7 -> Gm7 -> A7sus4)
        chords = [
            (146.83, 220.00, 261.63, 329.63),
            (116.54, 174.61, 220.00, 293.66),
            (196.00, 233.08, 293.66, 349.23),
            (110.00, 164.81, 196.00, 293.66),
        ]
        bar_sec = 4.0
        out = np.zeros((n, 2), dtype=np.float64)
        total_bars = int(math.ceil(duration_sec / bar_sec))
        for b in range(total_bars):
            start = int(round(b * bar_sec * sr))
            blen = min(int(round((bar_sec + 0.35) * sr)), n - start)
            if blen <= 0:
                break
            bt = np.arange(blen, dtype=np.float64) / float(sr)
            env = np.minimum(1.0, bt / 0.45) * np.exp(-0.22 * bt)
            chord = chords[b % len(chords)]
            pad_l = np.zeros(blen, dtype=np.float64)
            pad_r = np.zeros(blen, dtype=np.float64)
            for idx, freq in enumerate(chord):
                det = 0.28 + idx * 0.11
                pad_l += np.sin(2.0 * np.pi * (freq - det) * bt) * (0.18 if idx == 0 else 0.11)
                pad_r += np.sin(2.0 * np.pi * (freq + det) * bt) * (0.18 if idx == 0 else 0.11)
            out[start : start + blen, 0] += pad_l * env
            out[start : start + blen, 1] += pad_r * env

        # Gentle warm pulse + vinyl air bed
        pulse = 0.72 + 0.28 * np.sin(2.0 * np.pi * 0.5 * t)
        out *= pulse[:, None]
        crackle = _butter_filter(rng.normal(0.0, 1.0, n), (1200.0, 3800.0), "bandpass", sr=sr, order=2) * 0.012
        out[:, 0] += crackle
        out[:, 1] += crackle * 0.9
        out = _butter_filter(out, 1950.0, "lowpass", sr=sr, order=2)
        out = _apply_fades(out, 0.25, 0.45, sr=sr)
        return np.clip(out * 0.78, -0.95, 0.95)

    raise ValueError(f"Unsupported BGM mood: {mood}")


def generate_sfx(cue: str, sr: int = TARGET_SR) -> np.ndarray:
    """Synthesize deterministic copyright-safe stereo SFX cue (n, 2) float64."""
    if not cue or cue == "none":
        return np.zeros((0, 2), dtype=np.float64)

    rng = np.random.default_rng(7718)

    if cue == "door-knock":
        # 3 crisp muffled hollow wooden door knocks with short hallway tail
        dur = 1.05
        n = int(dur * sr)
        mono = np.zeros(n, dtype=np.float64)
        for offset_s, gain in ((0.03, 0.95), (0.28, 0.85), (0.54, 1.0)):
            s = int(offset_s * sr)
            klen = min(int(0.14 * sr), n - s)
            kt = np.arange(klen, dtype=np.float64) / float(sr)
            thud = np.sin(2.0 * np.pi * 118.0 * kt) * np.exp(-36.0 * kt) * 0.85
            wood = np.sin(2.0 * np.pi * 265.0 * kt) * np.exp(-52.0 * kt) * 0.48
            slap = _butter_filter(rng.normal(0.0, 1.0, klen), (180.0, 1100.0), "bandpass", sr=sr, order=2) * np.exp(-90.0 * kt) * 0.72
            mono[s : s + klen] += _soft_clip(thud + wood + slap, 1.6) * gain
        sig = _add_hall_tail(_stereo(mono, 0.18), sr=sr, decay=0.28)
        return np.clip(_apply_fades(sig, 0.004, 0.12, sr=sr) * 0.88, -0.95, 0.95)

    if cue == "phone-buzz":
        # Double smartphone vibrate buzz on hard table
        dur = 1.05
        n = int(dur * sr)
        mono = np.zeros(n, dtype=np.float64)
        for offset_s, blen_s in ((0.04, 0.28), (0.48, 0.30)):
            s = int(offset_s * sr)
            blen = min(int(blen_s * sr), n - s)
            bt = np.arange(blen, dtype=np.float64) / float(sr)
            am = 0.55 + 0.45 * np.sin(2.0 * np.pi * 26.0 * bt)
            buzz = (
                np.sin(2.0 * np.pi * 150.0 * bt) * 0.58
                + np.sin(2.0 * np.pi * 300.0 * bt) * 0.32
                + np.sin(2.0 * np.pi * 450.0 * bt) * 0.16
            ) * am
            env = np.minimum(1.0, bt / 0.015) * np.minimum(1.0, (blen_s - bt) / 0.025)
            rattle = _butter_filter(rng.normal(0.0, 1.0, blen), (260.0, 1800.0), "bandpass", sr=sr, order=2) * am * 0.18
            mono[s : s + blen] += _soft_clip(buzz + rattle, 1.35) * env * 0.72
        return np.clip(_apply_fades(_stereo(mono, -0.15), 0.005, 0.04, sr=sr), -0.95, 0.95)

    if cue == "sting-hit":
        # Cinematic horror twist impact + screech tail
        dur = 2.0
        n = int(dur * sr)
        t = np.arange(n, dtype=np.float64) / float(sr)
        sub_f = 115.0 * np.exp(-5.5 * t) + 33.0
        sub = np.sin(2.0 * np.pi * np.cumsum(sub_f) / float(sr)) * np.exp(-2.1 * t) * 0.92
        screech = (
            np.sin(2.0 * np.pi * 740.0 * t) * 0.25
            + np.sin(2.0 * np.pi * 784.0 * t) * 0.24
            + np.sin(2.0 * np.pi * 1108.7 * t) * 0.18
        ) * np.exp(-1.7 * t)
        boom_noise = _butter_filter(rng.normal(0.0, 1.0, n), 1800.0, "lowpass", sr=sr, order=2) * np.exp(-4.2 * t) * 0.45
        sig = _stereo(_soft_clip(sub + screech + boom_noise, 1.4), 0.0)
        sig = _add_hall_tail(sig, sr=sr, decay=0.42)
        return np.clip(_apply_fades(sig, 0.003, 0.35, sr=sr) * 0.90, -0.95, 0.95)

    if cue == "heartbeat":
        # Double lub-dub pulse (2 slow tense heartbeats)
        dur = 1.9
        n = int(dur * sr)
        mono = np.zeros(n, dtype=np.float64)
        for beat_s in (0.04, 0.94):
            for sub_off, freq, amp in ((0.0, 56.0, 0.95), (0.21, 46.0, 0.68)):
                s = int((beat_s + sub_off) * sr)
                hlen = min(int(0.22 * sr), n - s)
                ht = np.arange(hlen, dtype=np.float64) / float(sr)
                attack = np.minimum(1.0, ht / 0.018)
                mono[s : s + hlen] += np.sin(2.0 * np.pi * freq * ht) * attack * np.exp(-15.0 * ht) * amp
        mono = _soft_clip(_butter_filter(mono, 180.0, "lowpass", sr=sr, order=2), 1.7)
        return np.clip(_apply_fades(_stereo(mono, 0.0), 0.005, 0.14, sr=sr) * 0.92, -0.95, 0.95)

    if cue == "whoosh":
        # Smooth stereo transition swoosh
        dur = 0.62
        n = int(dur * sr)
        t = np.arange(n, dtype=np.float64) / float(sr)
        noise = rng.normal(0.0, 1.0, n)
        low = _butter_filter(noise, (180.0, 900.0), "bandpass", sr=sr, order=2)
        high = _butter_filter(noise, (900.0, 4200.0), "bandpass", sr=sr, order=2)
        sweep = np.sin(np.pi * t / dur)
        blend = np.clip(t / dur, 0.0, 1.0)
        body = (low * (1.0 - blend) + high * blend) * (sweep ** 1.4) * 1.45
        pan_l = np.cos(blend * math.pi * 0.5)
        pan_r = np.sin(blend * math.pi * 0.5)
        sig = np.stack([body * pan_l, body * pan_r], axis=1)
        return np.clip(_apply_fades(sig, 0.01, 0.08, sr=sr) * 0.78, -0.95, 0.95)

    if cue == "comedy-boing":
        # Cartoon pitch-bent spring boing + crisp rim snap
        dur = 0.68
        n = int(dur * sr)
        t = np.arange(n, dtype=np.float64) / float(sr)
        vib = 1.0 + 0.18 * np.sin(2.0 * np.pi * 15.0 * t) * np.exp(-3.2 * t)
        base_f = (210.0 + 280.0 * (1.0 - np.exp(-10.0 * t))) * vib
        phase = 2.0 * np.pi * np.cumsum(base_f) / float(sr)
        spring = (np.sin(phase) + 0.35 * np.sin(phase * 2.0)) * np.exp(-4.6 * t) * 0.72
        rim_n = min(int(0.03 * sr), n)
        rt = np.arange(rim_n, dtype=np.float64) / float(sr)
        rim = np.sin(2.0 * np.pi * 920.0 * rt) * np.exp(-90.0 * rt) * 0.55
        mono = spring
        mono[:rim_n] += rim
        return np.clip(_apply_fades(_stereo(mono, 0.0), 0.002, 0.06, sr=sr) * 0.85, -0.95, 0.95)

    raise ValueError(f"Unsupported SFX cue: {cue}")


def read_wav_float_stereo(path: Path, target_sr: int = TARGET_SR) -> tuple[np.ndarray, int]:
    """Read 16-bit PCM WAV into stereo float64 array in [-1, 1]."""
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if sw != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got sampwidth={sw}: {path}")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768.0
    if ch == 1:
        stereo = np.stack([samples, samples], axis=1)
    elif ch == 2:
        stereo = samples.reshape(-1, 2)
    else:
        mono = samples.reshape(-1, ch).mean(axis=1)
        stereo = np.stack([mono, mono], axis=1)
    if sr != target_sr and len(stereo) > 0:
        old_x = np.linspace(0.0, 1.0, len(stereo), endpoint=False)
        new_len = max(1, int(round(len(stereo) * target_sr / float(sr))))
        new_x = np.linspace(0.0, 1.0, new_len, endpoint=False)
        l_ch = np.interp(new_x, old_x, stereo[:, 0])
        r_ch = np.interp(new_x, old_x, stereo[:, 1])
        stereo = np.stack([l_ch, r_ch], axis=1)
    return stereo, target_sr


def write_wav_stereo(path: Path, audio: np.ndarray, sr: int = TARGET_SR) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(audio, dtype=np.float64)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=1)
    arr = np.clip(arr, -0.99, 0.99)
    pcm = (arr * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def _speech_duck_envelope(voice_stereo: np.ndarray, sr: int = TARGET_SR, duck_floor: float = 0.34) -> np.ndarray:
    """Compute smooth gain multiplier in [duck_floor, 1.0] to duck BGM during speech."""
    n = len(voice_stereo)
    if n == 0:
        return np.ones(0, dtype=np.float64)
    energy = np.max(np.abs(voice_stereo), axis=1)
    win = max(1, int(sr * 0.08))
    kernel = np.ones(win, dtype=np.float64) / float(win)
    smoothed = np.convolve(energy, kernel, mode="same")
    # Threshold speech vs silence cleanly
    active = np.clip((smoothed - 0.025) / 0.08, 0.0, 1.0)
    # Slow release tail so BGM breathes naturally between syllables
    release_win = max(1, int(sr * 0.30))
    rel_kernel = np.exp(-np.arange(release_win, dtype=np.float64) / max(1.0, sr * 0.11))
    rel_kernel /= rel_kernel.sum()
    active_smooth = np.clip(np.convolve(active, rel_kernel, mode="same") * 1.35, 0.0, 1.0)
    return 1.0 - active_smooth * (1.0 - duck_floor)


def mix_master_audio(
    project_data: dict[str, Any],
    voice_wav_path: Path | None,
    out_mix_path: Path,
    sr: int = TARGET_SR,
) -> dict[str, Any]:
    """Mix voiceover + shot-aligned SFX + ducked BGM + loudnorm (-14 LUFS)."""
    audio_cfg = project_data.get("audio") if isinstance(project_data.get("audio"), dict) else {}
    bgm_mood = str(audio_cfg.get("bgmMood", "none"))
    if bgm_mood not in VALID_BGM_MOODS:
        bgm_mood = "none"
    bgm_vol = float(np.clip(float(audio_cfg.get("bgmVolume", 0.28)), 0.0, 1.0))
    sfx_vol = float(np.clip(float(audio_cfg.get("sfxVolume", 0.65)), 0.0, 1.0))

    shots = project_data.get("shots", [])
    gap_sec = max(0.0, min(3.0, float(project_data.get("shotGapSec", 0.25))))
    shot_starts: list[tuple[float, str]] = []
    cursor = 0.0
    for i, s in enumerate(shots):
        cue = str(s.get("sfxCue") or "none")
        if cue in VALID_SFX_CUES and cue != "none":
            shot_starts.append((cursor, cue))
        cursor += max(0.4, float(s.get("durationSec", 4.0)))
        if i < len(shots) - 1:
            cursor += gap_sec

    if voice_wav_path and voice_wav_path.exists():
        voice, _ = read_wav_float_stereo(voice_wav_path, sr)
        n = len(voice)
        duration_sec = n / float(sr)
    else:
        duration_sec = max(0.5, float(project_data.get("totalDurationSec") or cursor or 4.0))
        n = int(round(duration_sec * sr))
        voice = np.zeros((n, 2), dtype=np.float64)

    bgm = generate_bgm(bgm_mood, duration_sec, sr=sr)
    if len(bgm) < n:
        bgm = np.pad(bgm, ((0, n - len(bgm)), (0, 0)))
    bgm = bgm[:n]
    duck = _speech_duck_envelope(voice, sr=sr, duck_floor=0.32) if np.max(np.abs(voice)) > 1e-4 else np.ones(n)
    bgm_bus = bgm * bgm_vol * duck[:, None]

    sfx_bus = np.zeros((n, 2), dtype=np.float64)
    placed_sfx: list[dict[str, Any]] = []
    for start_s, cue in shot_starts:
        sfx_arr = generate_sfx(cue, sr=sr)
        if len(sfx_arr) == 0:
            continue
        start_idx = max(0, int(round(start_s * sr)))
        if start_idx >= n:
            continue
        copy_len = min(len(sfx_arr), n - start_idx)
        sfx_bus[start_idx : start_idx + copy_len] += sfx_arr[:copy_len] * sfx_vol
        placed_sfx.append({"cue": cue, "startSec": round(start_s, 3)})

    mix = voice + bgm_bus + sfx_bus
    peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
    if peak > 0.96:
        mix = np.tanh(mix / peak * 1.15) * 0.92

    ffmpeg = _get_ffmpeg_exe()
    out_mix_path.parent.mkdir(parents=True, exist_ok=True)
    if ffmpeg:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            raw_tmp = Path(tf.name)
        try:
            write_wav_stereo(raw_tmp, mix, sr=sr)
            res = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-i",
                    str(raw_tmp),
                    "-af",
                    "loudnorm=I=-14:TP=-1.5:LRA=11",
                    "-ar",
                    str(sr),
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(out_mix_path),
                ],
                capture_output=True,
                text=True,
            )
            if res.returncode != 0:
                write_wav_stereo(out_mix_path, mix, sr=sr)
        finally:
            raw_tmp.unlink(missing_ok=True)
    else:
        write_wav_stereo(out_mix_path, mix, sr=sr)

    final_arr, _ = read_wav_float_stereo(out_mix_path, sr)
    rms = float(np.sqrt(np.mean(final_arr * final_arr))) if len(final_arr) else 0.0
    return {
        "ok": True,
        "output": str(out_mix_path),
        "bgmMood": bgm_mood,
        "sfxCount": len(placed_sfx),
        "sfx": placed_sfx,
        "durationSec": round(len(final_arr) / float(sr), 4),
        "rms": round(rms, 5),
        "loudnorm": bool(ffmpeg),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Copyright-safe procedural SFX & BGM studio for /megen")
    parser.add_argument("--project", default=None, help="Path to project.json")
    parser.add_argument("--voice", default=None, help="Optional master_voice.wav path")
    parser.add_argument("--out", required=True, help="Output WAV path")
    parser.add_argument("--bgm", choices=list(VALID_BGM_MOODS), default=None, help="Generate standalone BGM mood")
    parser.add_argument("--sfx", choices=list(VALID_SFX_CUES), default=None, help="Generate standalone SFX cue")
    parser.add_argument("--duration", type=float, default=12.0, help="Duration for standalone BGM")
    args = parser.parse_args()

    out_path = Path(args.out)
    if args.sfx:
        arr = generate_sfx(args.sfx)
        write_wav_stereo(out_path, arr)
        print(json.dumps({"ok": True, "sfx": args.sfx, "out": str(out_path), "samples": len(arr)}))
        return 0
    if args.bgm:
        arr = generate_bgm(args.bgm, args.duration)
        write_wav_stereo(out_path, arr)
        print(json.dumps({"ok": True, "bgm": args.bgm, "out": str(out_path), "samples": len(arr)}))
        return 0
    if not args.project:
        parser.error("Provide --project, --bgm, or --sfx.")

    proj = json.loads(Path(args.project).read_text(encoding="utf-8"))
    voice_path = Path(args.voice) if args.voice else None
    result = mix_master_audio(proj, voice_path, out_path)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
