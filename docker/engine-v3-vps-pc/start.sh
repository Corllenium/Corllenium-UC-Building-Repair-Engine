#!/usr/bin/env bash
set -euo pipefail

# 1. Start Virtual X11 Display (:99) — AI Agent's Personal Desktop Screen
Xvfb :99 -screen 0 1440x900x24 -ac +extension GLX +render -noreset &
sleep 1

# 2. Lightweight Window Manager
fluxbox &
sleep 1

# 3. VNC Server + noVNC Browser Bridge (port 6080)
x11vnc -display :99 -rfbport 5900 -forever -shared -nopw -quiet &
websockify --web=/usr/share/novnc/ 6080 localhost:5900 &

# 4. Launch Blender GUI inside the Agent's Virtual Desktop (watchable live via noVNC!)
if [ -f /data/floors/CHTM_F01.blend ]; then
  blender /data/floors/CHTM_F01.blend &
else
  blender &
fi

# 5. Start Engine V3 FastAPI + Studio UI + Second Brain Server (:8055)
exec /opt/v3venv/bin/uvicorn vps_api:app --host 0.0.0.0 --port 8055
