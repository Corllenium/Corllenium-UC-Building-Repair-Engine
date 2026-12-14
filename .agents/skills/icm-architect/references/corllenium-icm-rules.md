# Corllenium ICM Guardrails

1. **Locked 1:1 Repo Roots (`01`–`06`):** Never rename, merge, or move top-level `D:\PROJECTS\01-` through `06-` repository roots during Restructure Mode; each has a locked GitHub remote in `config/project-map.json`.
2. **Zero Bulk Files on `C:`:** Store generated graphs (`viz.html`), temporary staging copies, and `_archive/` backups on `D:` (e.g. `D:\SOFTWARE\AI TOOLS SETUP\python-runtime\temp`).
3. **Python Runtime:** Run `_tools/links.py`, `index.py`, `quotes.py`, and `viz.py` via `powershell -NoProfile -ExecutionPolicy Bypass -File D:\PROJECTS\01-Corllenium-Agent-Hub\bin\python-d.ps1 <script.py> <target_dir>` (omit `-I` when calling `python-d.ps1` in Windows PowerShell 5.1 so `CmdletBinding` does not treat `-I` as `-InformationAction`).
4. **Primary ICM Targets:** `11-Corllenium-Storyboard-Canvas\projects\<slug>\` (`00_brief`..`09_delivery`), new standalone workflow folders (`d:\SOFTWARE\AI TOOLS SETUP`), and read-only Walk Tests (`links.py`) across existing stage contracts.
