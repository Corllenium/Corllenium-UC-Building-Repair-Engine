FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    DISPLAY=:99 \
    VNC_PORT=5900 \
    NOVNC_PORT=6080 \
    API_PORT=8055 \
    BLENDER_BIN=/usr/bin/blender

# 1. Virtual Desktop (Xvfb + Fluxbox + x11vnc + noVNC) + Blender + Python 3
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv \
    xvfb fluxbox x11vnc novnc websockify \
    blender \
    libgl1 libglu1-mesa libxrender1 libxfixes3 libxi6 libxkbcommon0 libsm6 libice6 \
    curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# 2. Isolated Python V3 runtime (Shapely, SciPy, Trimesh, Earcut, OpenCV, skimage, FastAPI, Uvicorn)
RUN python3 -m venv /opt/v3venv && \
    /opt/v3venv/bin/pip install --no-cache-dir --upgrade pip && \
    /opt/v3venv/bin/pip install --no-cache-dir \
      numpy shapely scipy trimesh mapbox-earcut \
      opencv-python-headless pillow scikit-image \
      fastapi uvicorn pydantic

WORKDIR /app
COPY app/ /app/
COPY start.sh /start.sh
RUN chmod +x /start.sh

EXPOSE 8055 6080
CMD ["/start.sh"]
