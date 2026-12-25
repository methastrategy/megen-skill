# 3D Cel-Shaded Actor & Audio-First Cutscene Pipeline

Clean-room specification for producing stylized zero-Blender 3D storytelling shorts (`9:16` TikTok/Reels or `16:9` cinema) using procedural `Three.js` geometry, pluggable Thai voiceover TTS, deterministic frame stepping, and bidirectional sync with a visual studio UI (`meAnima` (`meMotion`)).

---

## 1. 3-Stage Creative Loop

Split generation into three reviewable stages instead of one fragile prompt:

1. **Actor Studio (Look-Dev):** Build the articulated R15 rig, stepped toon shading, black inverted-hull ink outlines, procedural `CanvasTexture` cloth folds/props, contact shadow, and preview toggles (`expressions`, `poses`, `blink`, `talk`). Critique a front + 3/4 screenshot before building the scene.
2. **Cutscene Stage (Blocking & Timing):** Place the approved actor inside an atmospheric set (e.g., night condo, rain particles, flickering key light). Drive shot durations **from measured audio length**, expose `window.renderFrame(tSec)`, and respect **`9:16` TikTok Safe-Zone** overlays so right-side icons and bottom captions never cover Thai subtitles.
3. **Voiceover & Deterministic Render:** Generate per-shot voiceover WAVs + `24fps` RMS mouth-open envelopes first, concatenate `audio/master_voice.wav`, then step frames deterministically via `<skill_dir>/scripts/render_engine.py` (`Playwright` WebGL2 + `WebCodecs` / `imageio_ffmpeg`). Never rely on live `MediaRecorder` playback for final output.

---

## 2. Procedural R15 Cel-Shaded Rig & Canvas Textures

- **Hierarchy:** `root -> pelvis -> torso -> head (+ eyes, eyelids, mouth plate)` and articulated `upper/lower arms` + `upper/lower legs` + optional `prop` mount (`handRight`).
- **Toon Material:** Use `THREE.MeshToonMaterial` with a 3-band `DataTexture` gradient (`NearestFilter`, no mipmaps) for crisp anime/cel lighting bands.
- **Inverted-Hull Outline:** Clone geometry into a slightly scaled (`1.03–1.05`) `THREE.MeshBasicMaterial({ color: 0x0b0e16, side: THREE.BackSide })` child mesh so black ink outlines track perspective smoothly without post-processing passes.
- **Grounded Contact Shadow:** Place a soft radial-gradient `CanvasTexture` plane at `y = 0.004` directly under the actor root; zero floating feet.
- **Procedural Thai Prop Screens & Cloth Folds:** Wait for `document.fonts.ready` before painting text onto `CanvasTexture`, and always provide a Thai fallback stack (`"IBM Plex Sans Thai", "Leelawadee UI", "Tahoma", sans-serif`).

---

## 3. Shared SSOT Contract (`project.json` v1)

Both `megen-skill` scripts and the `meAnima` (`meMotion`) Studio UI read/write the same `project.json`:

- **Override Preservation (`cameraLockedByUser`):** When the human director orbits the viewport and clicks **Save Camera to Shot**, the UI sets `cameraLockedByUser: true`. Subsequent AI script updates **must preserve** locked `camera` transforms instead of overwriting them.
- **Audio-First Timeline:** After `<skill_dir>/scripts/tts_bridge.py` runs, each shot receives `durationSec` (`durationSource: "audio"`), `voice.audioFile`, and `voice.envelopeFile` (`24fps` array of normalized `0.0–1.0` RMS values for lip-sync).
- **Safe-Zone Framing (`9:16`):** Keep focal faces and Thai subtitles inside the central safe band (avoid right `~15%` action icons and bottom `~22%` caption overlay).

---

## 4. Loopback Bridge & Rendering Commands

```text
# 1. Scaffold a starter 9:16 Bangkok Night Condo project (v1.1, 2 actors)
python <skill_dir>/scripts/studio_server.py --init-demo ./megen_demo

# 2. Generate Thai voiceover WAVs + 24fps lip-sync envelopes + SFX/BGM mix
python <skill_dir>/scripts/tts_bridge.py --project ./megen_demo/project.json --provider auto

# 3. Start the loopback bridge (127.0.0.1:4173) for live hot-reload with meAnima Studio
python <skill_dir>/scripts/studio_server.py --project-dir ./megen_demo --port 4173

# 4. Headless deterministic Full HD 9:16 render (audio-locked)
python <skill_dir>/scripts/render_engine.py --html ./megen_demo/scene_render.html --audio ./megen_demo/audio/master_mix.wav --width 1080 --height 1920 --fps 24 --duration 30.0 --out ./megen_demo/out/short_9x16.mp4
```

### Security Invariants
- `studio_server.py` binds strictly to `127.0.0.1` loopback (never `0.0.0.0`) and enforces loopback `Host` header validation against DNS rebinding.
- Every asset/read/write path is resolved and verified with `Path.resolve().is_relative_to(project_root)` to reject path traversal, with `X-Content-Type-Options: nosniff`.
- CORS allows only `http://localhost:*`, `http://127.0.0.1:*`, `tauri://localhost`, and `https://meanima.vercel.app`.
