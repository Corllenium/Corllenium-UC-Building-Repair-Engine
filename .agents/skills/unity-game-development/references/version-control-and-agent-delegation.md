# Unity Version Control & Multi-Agent Delegation Architecture

## 1. Version Control Decision Framework: GitHub vs. Unity Version Control (Gluon)

### The Dual-System Hazard
**Rule:** Never initialize Unity Version Control (Plastic SCM) and Git on the exact same root directory. Their background daemons, lock files, and hidden tracking directories (`.git` vs `.plastic`) conflict, corrupting working copies and causing phantom checkout states.

### Feature Comparison
- **GitHub + Git LFS:**
  - *Best For:* Multi-agent coding workflows (Hermes, Claude Code, Codex), procedural scripting pipelines (Python/Blender), automated CI/CD, and GitFlow branching.
  - *Requirement:* Must configure `UnityYAMLMerge` and mark binary scene/model formats as `lockable` in `.gitattributes`.
- **Unity Version Control (Plastic SCM / Gluon):**
  - *Best For:* Dedicated 3D artists, level designers, and non-programmers using the Unity Editor GUI or Gluon client.
  - *Gluon Advantage:* Allows partial workspace syncs (checking out only a specific 3D model or texture rather than cloning a 50GB+ repository) with automatic exclusive locks.
- **Recommended Architecture:** Use GitHub + Git LFS as the primary, authoritative repository. If artists require Gluon, isolate artist binary staging into an external asset package or submodule, never on top of the main Git working copy.

---

## 2. Production `.gitattributes` for Unity & Git LFS

Place this file at the project root to enable `UnityYAMLMerge` and exclusive locking:

```gitattributes
# Unity YAML SmartMerge for text assets
*.unity merge=unityyamlmerge
*.prefab merge=unityyamlmerge
*.asset merge=unityyamlmerge
*.meta merge=unityyamlmerge

# 3D Binary Meshes (Lockable to prevent simultaneous edits)
*.fbx filter=lfs diff=lfs merge=lfs -text lockable
*.obj filter=lfs diff=lfs merge=lfs -text lockable
*.blend filter=lfs diff=lfs merge=lfs -text lockable
*.dae filter=lfs diff=lfs merge=lfs -text lockable

# Textures and Large Binary Media
*.png filter=lfs diff=lfs merge=lfs -text
*.jpg filter=lfs diff=lfs merge=lfs -text
*.psd filter=lfs diff=lfs merge=lfs -text lockable
*.exr filter=lfs diff=lfs merge=lfs -text
*.tif filter=lfs diff=lfs merge=lfs -text

# Scenes & Native Assets (Lockable)
*.unity filter=lfs diff=lfs merge=lfs -text lockable
*.asset filter=lfs diff=lfs merge=lfs -text lockable
*.dll filter=lfs diff=lfs merge=lfs -text
```

### Registering `UnityYAMLMerge` in Git Config
```bash
git config merge.unityyamlmerge.name "Unity SmartMerge"
git config merge.unityyamlmerge.driver "\"C:/Program Files/Unity/Hub/Editor/<VERSION>/Editor/Data/Tools/UnityYAMLMerge.exe\" merge -h -p -- \"%O\" \"%B\" \"%A\" \"%A\""
git config merge.unityyamlmerge.recursive binary
```

---

## 3. GitFlow Branching Model for Multi-Agent Workflows

Map agent delegation directly to the GitFlow tier structure:

1. **`main`:** Production-ready release builds. Locked against direct commits.
2. **`develop`:** Stable integration branch. All feature agents merge here via PR or validated fast-forward.
3. **`feature/<task-id>`:** Dedicated, short-lived branch created for each agent task.
4. **Git Worktree Isolation:**
   - Always spawn subagents into separate worktrees:
     ```bash
     git worktree add .worktrees/feature-<id> -b feature/<id> develop
     ```
   - Each worktree gives the subagent an isolated filesystem, preventing file locking conflicts with the main working directory.
   - Clean up after merge:
     ```bash
     git worktree remove .worktrees/feature-<id>
     git branch -d feature/<id>
     ```

---

## 4. Multi-Agent Scene Modularization Rule

**Pitfall:** Subagents editing the same `.unity` scene file concurrently will cause unresolvable YAML merge conflicts. `UnityYAMLMerge` can resolve simple component additions, but concurrent transform hierarchies and GUID rewrites frequently produce silent scene corruption.

**Mandatory Invariant:**
- **Decompose Scenes into Prefab Variants or Subscenes:**
  Before dispatching parallel subagents, break monolithic scenes into discrete modular prefabs (e.g. `ZoneA_Terrain.prefab`, `ZoneB_Waterfall.prefab`, `Lighting_Environment.prefab`).
- Assign exactly **one** subagent per modular prefab.
- Never dispatch two concurrent subagents with write access to the same `.unity` scene or `.prefab` asset.
