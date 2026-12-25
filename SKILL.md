---
name: megen-skill
description: "[ผลิตสื่อมัลติมีเดีย] สตูดิโอรวมผู้กำกับ AI และโมชันวิดีโอ 3D ด้วยโค้ด — ใช้เมื่อสร้างคลิป ละครสั้น หรือแอนิเมชัน 3D (Autonomous AI director, code-video, motion graphics)"
---

# Universal Media Studio (`/megen-skill`)

สตูดิโอผลิตสื่อมัลติมีเดียครบวงจร ผสาน 2 ขุมพลังเข้าด้วยกันในคำสั่งเดียว: **(1) Autonomous Generative AI Director** สำหรับงานละครสั้น สตอรี่บอร์ด พร้อมท่อ Zero-Fluff Prompting และ **(2) Deterministic Code Motion Graphics** สำหรับงาน 3D WebGL 60fps และดนตรีสังเคราะห์ Pure Math DSP

---

## 1. สถาปัตยกรรมสตูดิโอ (Studio Architecture)

```mermaid
flowchart TD
    User["/megen-skill [โจทย์ / สไตล์]"] --> Router{"ตรวจจับโหมด"}
    
    subgraph EngineAI ["Engine A: AI Director (Zero-Fluff)"]
        Router -->|สตอรี่บอร์ด/ละครสั้น| A1["1. Script & 10 Beats"]
        A1 --> A2["2. Zero-Fluff Prompt & Consistency"]
        A2 --> A3["3. Checkpoint Ledger (manifest.json)"]
        A3 --> A4["4. Chrome Flow / Subagent Gen"]
    end

    subgraph EngineCode ["Engine B: Code Motion (WebGL & DSP)"]
        Router -->|3D Motion/Math| B1["1. SSOT (timeline.json)"]
        B1 --> B2["2. Pure Math DSP Audio (PolyBLEP/Moog)"]
        B1 --> B3["3. WebGL Scene (renderFrame)"]
        B2 & B3 --> B4["4. Zero-Disk Pipe (FFmpeg/WebCodecs)"]
    end

    subgraph EngineHybrid ["Engine C: Hybrid Composite"]
        A4 & B4 --> C1["ผสานภาพ AI + ไตเติล 3D + ดนตรี DSP"]
        C1 --> C2["Player & Video Export (post_production.py)"]
    end

    A4 & B4 & C2 --> Out["ส่งมอบผลงาน 1080p & Scorecard"]
```

---

## 2. ขั้นตอนการทำงานตามแต่ละโหมด

### โหมด A: Generative AI Director (`/megen-skill` หรือ `--mode ai`)
1. **Storyboard Breakdown**: วิเคราะห์พล็อต แตก 3-10 ฉากตามโครงสร้างสากล (ดู `references/storyboard_templates.md`)
2. **Zero-Fluff Prompt Engine**: เขียน Prompt ตามสูตร 8 ลำดับความสำคัญ แบนคำขยะคุณภาพ (`8k`, `masterpiece`, `smooth skin`) พร้อมใช้ Camera as Style Tokens (`ARRI Alexa 35`, `Hasselblad X2D`, `Leica M11`, `100mm macro f/4.0`)
3. **Engine-Specific Formatting**:
   - *Flux.1*: ใช้ Positive Substitutions ห้ามใส่ Negative Prompt
   - *Midjourney v6*: บังคับ `--style raw --s 75` หลีกเลี่ยง `--no`
   - *Stable Diffusion*: Comma-separated tags พร้อม Negative Baseline มาตรฐาน
4. **Checkpoint Ledger**: คุมสถานะฉากและ Timecode ผ่าน `scripts/orchestrator.py`
5. **Execution Route**: สั่งเจนผ่าน `image-generator` หรือ Chrome Google Flow (`scripts/chrome_flow_automator.py`)
6. **Post-Production**: ประกอบภาพเป็น Animatic MP4 หรือเปิด `storyboard_player.html`

### โหมด B: Deterministic Code Motion (`/megen-skill --mode code` หรือ `/code-video`)
1. **Timeline SSOT**: กำหนด BPM, คิวเหตุการณ์, มุมกล้องใน `timeline.json`
2. **Pure Math Audio DSP**: สังเคราะห์ Supersaw, Moog 24dB Ladder, Reverb ด้วย `scripts/dsp_audio_toolkit.py` (ดู `references/deterministic-av-pipeline.md`)
3. **Deterministic WebGL**: เขียนฉาก Three.js/GLSL ควบคุมด้วย `window.renderFrame(t)` ตามเวลาสัมบูรณ์
4. **Zero-Disk Headless Pipe**: เรนเดอร์ 1080p60 สตรีมตรงเข้า FFmpeg x264 หรือ WebCodecs GPU ด้วย `scripts/render_engine.py`

### โหมด B.2: 3D Cel-Shaded Actor & Audio-First Cutscene (`references/3d-actor-cutscene-pipeline.md`)
1. **Actor Studio -> Cutscene Stage**: สร้างตัวละคร R15 Cel-Shaded (รองรับ 1–2 ตัวละคร, ทรงผม `short`/`long`/`bob`, prop `phone`/`coffee`/`mic`) + 4 ฉาก 3D + แทรกภาพ AI รายช็อต (`fullscreen`/`backdrop`) รองรับ `9:16` (`1080x1920`) และ `16:9` (`1920x1080`)
2. **Audio-First TTS, SFX & BGM Mix**: สร้างเสียงพากย์ไทยหลายตัวละครผ่าน `scripts/tts_bridge.py` (`auto` / `edge` / `gemini` / `wav`) พร้อมแจ้ง `actualVoice` อย่างโปร่งใสหากมีการใช้เสียงสำรอง และผสมเพลง/SFX ไร้ลิขสิทธิ์จาก `scripts/sfx_bgm_synth.py` (`-14 LUFS`, ducking) ลง `audio/master_mix.wav`
3. **Dual-Mode Visual Companion & MCP (`127.0.0.1:4173`)**: เปิด `scripts/studio_server.py` (รองรับ `--static-dir <dist>` เพื่อให้ packaged Tauri `.exe` เรนเดอร์ `?render=1` ได้โดยไม่ต้องเปิด Vite, `POST /api/assets/upload` ภาพแทรก, `POST /api/audio/upload` เสียง `.wav/.mp3`, `POST /api/render/thumbnail` รูปปก) และสั่งงานจาก AI/MCP client ผ่าน `scripts/megen_skill_mcp.py`

### โหมด C: Hybrid Composite (`/megen-skill --hybrid`)
ผสานภาพคีย์เฟรม AI เข้ากับการจัดวาง 3D Kinetic Card, Audio Spectrum, ไตเติล 3D และเพลงสังเคราะห์ที่จังหวะลงล็อก 100%

---

## 3. สคริปต์หลักในสตูดิโอ (Studio Tooling)

- **`scripts/orchestrator.py`**: คุม State Machine, ล็อกตัวละคร, ซิงก์ Timecode และตรวจแก้ Prompt (Lint & Build)
  - สร้างโปรเจกต์: `python <skill_dir>/scripts/orchestrator.py init --project "Title" --out ./proj --bpm 128`
  - ตรวจคุณภาพ Prompt: `python <skill_dir>/scripts/orchestrator.py lint-prompt --prompt "text"`
  - สร้าง Prompt Zero-Fluff: `python <skill_dir>/scripts/orchestrator.py build-prompt --subject "..." --engine flux`
  - ตรวจสอบสถานะ: `python <skill_dir>/scripts/orchestrator.py status --out ./proj`
- **`scripts/chrome_flow_automator.py`**: คุม Chrome เชื่อมต่อ Google Flow (`flow.google.com`) แบบอัตโนมัติ
  - เจนตาม Manifest: `python <skill_dir>/scripts/chrome_flow_automator.py --manifest manifest.json --force`
- **`scripts/dsp_audio_toolkit.py`**: สังเคราะห์เสียงบริสุทธิ์ PolyBLEP Supersaw, Moog Ladder, Drums
  - ซิงก์ไทม์ไลน์: `python <skill_dir>/scripts/dsp_audio_toolkit.py --timeline timeline.json --out audio_master.wav`
- **`scripts/render_engine.py`**: ท่อเรนเดอร์ WebGL 60fps (FFmpeg In-Memory Pipe & WebCodecs GPU)
  - เรนเดอร์ 60fps: `python <skill_dir>/scripts/render_engine.py --html scene.html --audio audio.wav --fps 60 --duration 15.0 --out out.mp4`
- **`scripts/sfx_bgm_synth.py`**: สังเคราะห์เพลงพื้นหลังและเสียงประกอบไร้ลิขสิทธิ์ 100% (`numpy`/`scipy` -> `-14 LUFS` ducked `audio/master_mix.wav`)
- **`scripts/tts_bridge.py`**: ท่อสร้างเสียงพากย์ไทยหลายตัวละคร (`auto` / `edge` / `gemini` / `wav`) -> Normalized 48kHz WAV + `24fps` RMS mouth envelope + auto-mix SFX/BGM
  - ทดสอบแบบ Dry-Run: `python <skill_dir>/scripts/tts_bridge.py --project project.json --provider wav --dry-run`
- **`scripts/studio_server.py`**: Loopback Bridge (`127.0.0.1:4173`) พร้อม SSE Hot-Reload, ล็อกมุมกล้องแยกตาม `projectId`, อัปโหลดภาพ/เสียง (`POST /api/assets/upload`, `POST /api/audio/upload`), เสิร์ฟ UI (`--static-dir <dist>`), เรนเดอร์ Full HD `1080x1920` MP4 และรูปปก PNG
  - สร้างเดโม & เปิดเซิร์ฟเวอร์: `python <skill_dir>/scripts/studio_server.py --init-demo ./demo` และ `python <skill_dir>/scripts/studio_server.py --project-dir ./demo --static-dir ./dist --port 4173`
- **`scripts/megen_skill_mcp.py`**: Thin stdlib-only MCP stdio wrapper (`8` tools: `megen_health`, `megen_get_project`, `megen_update_project`, `megen_upload_asset`, `megen_upload_audio`, `megen_generate_voice_mix`, `megen_render_mp4`, `megen_render_thumbnail`) สำหรับ Claude Desktop / Cursor / Codex
- **`scripts/setup_megen_skill.ps1`**: สคริปต์ติดตั้งเครื่องมือบน Windows ในคำสั่งเดียว (`edge-tts`, `playwright`, `imageio-ffmpeg`, `numpy`, `scipy`, Chromium)
- **`scripts/post_production.py`**: ไดคัทสติกเกอร์, ประกอบ Animatic MP4, Hybrid 60fps และ Storyboard Player
  - สร้าง Player: `python <skill_dir>/scripts/post_production.py --manifest manifest.json --player --audio audio.wav`
  - คอมไพล์ Animatic: `python <skill_dir>/scripts/post_production.py --manifest manifest.json --animatic --audio audio.wav --out out.mp4`

---

## 4. เอกสารอ้างอิงและเทมเพลต (References)

- **`references/storyboard_templates.md`**: สูตร Zero-Fluff 8 ลำดับ, บัญชีคำแบน, Camera Tokens, กฎ 10 Beats
- **`references/deterministic-av-pipeline.md`**: ทฤษฎี DSP สังเคราะห์เสียงคณิตศาสตร์ และสัญญาเรนเดอร์ WebGL
- **`references/nextgen-dsp-and-webcodecs.md`**: สถาปัตยกรรม WebCodecs Zero-IPC และ PolyBLEP Supersaw
- **`references/hyperframes-code-video.md`**: สถาปัตยกรรมสร้างวิดีโอจากโค้ด HTML/CSS/GSAP ด้วย Headless Frame-by-Frame (HyperFrames Protocol)
- **`references/motion-graphics-20-stack.md`**: สถาปัตยกรรม 20 Open-Source Repos สตูดิโอ Motion Graphics, Three.js 3D, Librosa Audio-Reactive, WhisperX, Remotion vs HyperFrames
- **`references/3d-actor-cutscene-pipeline.md`**: สถาปัตยกรรม R15 Cel-Shaded Actor, `CanvasTexture` ภาษาไทย, `9:16` TikTok Safe-Zone, Audio-First Lip-Sync, และ Loopback Bridge `127.0.0.1`

---

## 5. ตัวอย่างคำสั่งใช้งาน

```markdown
# 1. ละครสั้นการ์ตูน AI 5 ตอน ด้วยสูตร Zero-Fluff
/megen-skill ทำคลิปละครสั้น 5 ตอน สไตล์ Stop-motion เรื่องนักสำรวจค้นพบถ้ำคริสตัลโบราณ

# 2. 3D Motion Graphics ด้วยโค้ด WebGL 60fps + ดนตรีสังเคราะห์
/megen-skill --mode code ทำโมชัน 3D Cyberpunk Neon Tunnel พร้อมเพลง Supersaw 128 BPM 15 วินาที

# 3. สั่งคุม Chrome เข้า Google Flow
/megen-skill --chrome-flow เจนฉากทั้ง 10 ฉากจาก manifest เข้าสู่ Google Flow

# 4. ประกอบ Animatic หรือ Hybrid 60fps
/megen-skill --hybrid รวมภาพสตอรี่บอร์ดเข้ากับ 3D Holographic Perspective และเสียง DSP
```
