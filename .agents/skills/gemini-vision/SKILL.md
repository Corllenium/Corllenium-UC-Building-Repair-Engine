---
name: gemini-vision
description: Use when you need a second pair of eyes on an image or the live screen without spending Claude quota — bulk screenshot triage, describing a Unity render or Blender viewport, checking what is on a monitor, or comparing before/after images. Runs Gemini 3.7 Flash locally via the project's own API key. Vision only; it never clicks or types.
---

# Gemini vision (gemini-look.py)

```bash
cd "D:/PROJECTS/UC/00-CLAUDE/visual-stack/research-agent"

python gemini-look.py "PROMPT" path/to/image.png     # analyse a file
python gemini-look.py "PROMPT"                       # capture + analyse the screen
python gemini-look.py --monitor 2 "PROMPT"           # a specific display
python gemini-look.py --model gemini-2.5-flash "..." # override the model
```

Config: `.env` beside the script — `GEMINI_API_KEY`, `GEMINI_MODEL` (default `gemini-3.7-flash`).
Works identically from Claude Code CLI, the desktop app, and VS Code — it is just a shell command.

## When this is worth using — and when it is not

**Claude can already read images directly.** Do not reach for this by default; passing an image to
Claude is usually better because the result stays in context and can be reasoned about further.

Use Gemini instead when:

| Situation | Why |
|---|---|
| **Bulk triage** — dozens of screenshots or renders | Cheap per-image; saves Claude quota for the reasoning |
| **Live screen capture** | Claude has no screen access; this does, via `mss` |
| **A specific monitor** on the 3-display rig | `--monitor N` |
| **Second opinion** on an ambiguous render | Independent model, different failure modes |

Do **not** use it when the answer must feed detailed reasoning — read the image with Claude instead.

## Pairs with the Unity CLI

```bash
cd "D:/PROJECTS/UC/01-UNITY/UC-Campus"
unity command capture_scene_view          # Editor renders to PNG
cd "D:/PROJECTS/UC/00-CLAUDE/visual-stack/research-agent"
python gemini-look.py "Any z-fighting or gaps in this paving?" <that png>
```

Independent of Unity's own auth — one does not affect the other.

## Limits

- **Vision only.** No clicking or typing. GUI automation lives in `gemini_ui_tars.py`, which needs
  the extra `ui_tars` package (**not installed** — `ModuleNotFoundError: ui_tars`).
- Images are downscaled to 1600 px before upload — tokens, not accuracy.
- `gemini-2.5-flash` **shuts down 2026-10-16**. Stay on `gemini-3.7-flash`.
- The key is billed to Gab's Google account. Do not loop it over hundreds of images without saying so.
