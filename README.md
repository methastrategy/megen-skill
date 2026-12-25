# megen-skill — Autonomous AI Media Director & 3D Cutscene Studio

Public standalone agent skill for AI coding agents (Antigravity, Claude Code, Codex, Cursor, Windsurf) combining:
- **AI Director (`--mode ai`):** Storyboard breakdown, Zero-Fluff prompt engineering, checkpoint ledger (`orchestrator.py`), and Google Flow automation (`chrome_flow_automator.py`).
- **3D Cel-Shaded Cutscene & Thai Voiceover Studio:** Multi-voice Thai TTS (`edge-tts` / `gemini-api` / custom `.wav`/`.mp3`), 100% copyright-safe procedural SFX & BGM synthesis (`numpy`/`scipy`, `-14 LUFS`), loopback companion server (`studio_server.py`) for **[meAnima Studio](https://meanima.vercel.app/)**, and deterministic **Full HD `1080x1920` / `1920x1080` MP4** rendering (`render_engine.py`).
- **MCP Ready (`megen_skill_mcp.py`):** Stdlib-only stdio MCP wrapper (`8` tools) for Claude Desktop, Cursor, and Codex.

---

## Installation

Clone or link into your agent skills hub (`~/.agents/skills/megen-skill` or `.claude/skills/megen-skill`):

```bash
git clone https://github.com/methastrategy/megen-skill.git ~/.agents/skills/megen-skill
```

Invoke with `/megen-skill` in your agent chat.

### Windows Media Runtime Setup (1 Command)

```powershell
powershell -ExecutionPolicy Bypass -File ".\scripts\setup_megen_skill.ps1"
```

Installs `edge-tts`, `playwright`, `imageio-ffmpeg`, `numpy`, `scipy`, and Playwright Chromium.

---

## Quick Start with meAnima Studio (`127.0.0.1:4173`)

```bash
python scripts/studio_server.py --init-demo ./my-episode
python scripts/studio_server.py --project-dir ./my-episode --port 4173
```

Pass `--static-dir <path-to-meMotion/dist>` to serve the full UI & `?render=1` directly from the loopback bridge (zero Vite dependency).

### MCP Configuration (Claude Desktop / Cursor / Codex)

```json
{
  "mcpServers": {
    "megen-skill": {
      "command": "python",
      "args": ["<path-to-megen-skill>/scripts/megen_skill_mcp.py"],
      "env": { "MEGEN_BRIDGE_URL": "http://127.0.0.1:4173" }
    }
  }
}
```

Tools exposed: `megen_health`, `megen_get_project`, `megen_update_project`, `megen_upload_asset`, `megen_upload_audio`, `megen_generate_voice_mix`, `megen_render_mp4`, `megen_render_thumbnail`.

---

## Verification

```bash
node scripts/verify.cjs
python -m unittest discover -s scripts -p "test_*.py" -v
```

---

## License

Licensed under the **[MIT License](LICENSE)** — Copyright (c) 2026 Metha / methastrategy.
