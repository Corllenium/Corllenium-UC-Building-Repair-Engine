# Corllenium Domain Routing & Pipeline Boundaries

> **Mandatory Rule for All AI Agents (Desktop Codex, Claude Code, Hermes Desktop, Gemini CLI, Phone Codex, Vertex AI):**
> When a user asks to fix, edit, build, or deploy something, check this routing table to select the correct repository before touching any files.

---

## The 4-Stage Geometry & Game Pipeline

```
  Stage 1: Raw Modeling
  ┌──────────────────────────────────────────────┐
  │ 06-Environment-Authoring                     │
  │ Master Blender models (.blend), terrain,     │
  │ waterfall, roads, and Python bpy scripts     │
  └──────────────────────┬───────────────────────┘
                         │ Raw architectural meshes / SketchUp exports
                         ▼
  Stage 2: Mathematical Geometry Repair
  ┌──────────────────────────────────────────────┐
  │ 05-Corllenium-UC-Building-Repair-Engine      │
  │ Embree 128-dir raycaster, planar face merge, │
  │ interior face purging, reversed normal flip  │
  └──────────────────────┬───────────────────────┘
                         │ Clean .fixed.obj (triangulated) & .ngon.obj
                         ▼
  Stage 3: Verification & Checkpoint Archive
  ┌──────────────────────────────────────────────┐
  │ 04-Corllenium-Building-Model-Repair          │
  │ Versioned checkpoints, review scenes, and    │
  │ inspection baselines before game adoption    │
  └──────────────────────┬───────────────────────┘
                         │ Accepted, verified 3D assets
                         ▼
  Stage 4: Game Client Adoption (Unity 6)
  ┌──────────────────────────────────────────────┐
  │ 03-Corllenium-UC-Game                         │
  │ Student campus exploration, player movement, │
  │ UI, indoor navigation, WebGL/Windows builds  │
  └──────────────────────────────────────────────┘
```

---

## Instant Routing Matrix

| User Request / Intent | Correct Working Repo | DO NOT DO THIS IN | Why? |
| :--- | :--- | :--- | :--- |
| **"Fix this building" / "Repair geometry" / "Delete gridlines / internal faces" / "Flip reversed normals"** | **`05-Corllenium-UC-Building-Repair-Engine`** | ❌ `03-Corllenium-UC-Game` | Geometry fixing must run through the proven Embree raycaster + Delaunay engine with 26-view orthographic guard. Never hack models in Unity. |
| **"Edit terrain / waterfall / roads / campus master Blender model"** | **`06-Environment-Authoring`** | ❌ `03-Corllenium-UC-Game` | Master 3D scene (`UC-ENVIRONMENT-MASTER.blend`) and Python `bpy_...` pipeline scripts live here. Unity only receives exported assets. |
| **"Check model repair checkpoints / baseline records / verified model archive"** | **`04-Corllenium-Building-Model-Repair`** | ❌ `03-Corllenium-UC-Game` | This is the durable publication and verification archive. |
| **"Player movement / Campus tour UI / Minimap / WebGL build / Unity lighting & materials"** | **`03-Corllenium-UC-Game`** | ❌ `06-Environment-Authoring`<br>❌ `05-Repair-Engine` | Unity is the game consumer. It consumes verified models; it does not author or repair raw geometry. |
| **"Siege game design / Next.js planning dashboard / waves / abilities"** | **`02-Corllenium-Siege`** | ❌ Other repos | Corllenium Siege planning dashboard. |
| **"Coordinate agents / update memory / plan mobile handoff / check skills"** | **`01-Corllenium-Agent-Hub`** | ❌ Other repos | Central coordination, shared memory, and skill manifests. |
