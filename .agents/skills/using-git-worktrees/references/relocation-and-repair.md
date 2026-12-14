# Git Worktree Relocation and Backlink Repair

## Architecture of Worktree Backlinks

A git worktree uses a bidirectional backlink between the main repository and the worktree checkout:
1. **Worktree side:** `<worktree>/.git` is a text file containing:
   ```
   gitdir: <main-repo>/.git/worktrees/<name>
   ```
2. **Main repository side:** `<main-repo>/.git/worktrees/<name>/gitdir` is a text file containing:
   ```
   <worktree>/.git
   ```

When either path changes (due to folder renames, directory numbering, or workspace consolidation), both references must be updated. If they are broken, `git worktree list` flags the worktree as `prunable` or git fails with `fatal: not a git repository`.

## Relocation Procedure

### 1. Extract Nested Worktrees First (Order of Operations)
Never move a parent repository while it contains nested worktrees or checkouts (e.g. inside `.worktrees/` or `.work/`).
* **Why:** Creating target directories for sub-worktrees first creates parent directory stubs on disk. When you subsequently attempt to rename the parent folder, the operation fails (`FileExistsError [WinError 183]` on Windows).
* **Rule:** Extract and relocate all nested worktrees to their final destination first. Clean up empty parent directories, and only then rename or move the base repository.
* **Safe Merge Fallback:** If the target repository directory already exists because sub-worktrees were moved into its `.worktrees/` folder earlier, do not attempt a top-level directory rename. Instead, move/rename all top-level items from the source into the destination directory individually, then remove the emptied source folder:
  ```python
  def safe_merge_dir(src, dst):
      os.makedirs(dst, exist_ok=True)
      for item in os.listdir(src):
          os.rename(os.path.join(src, item), os.path.join(dst, item))
      os.rmdir(src)
  ```

### 2. Windows Attribute Unprotection
On Windows, Git frequently sets the Hidden (`H`) and/or Read-Only (`R`) attributes on worktree `.git` pointer files.
* **Pitfall:** Attempting to rewrite `<worktree>/.git` programmatically fails with `PermissionError: [Errno 13] Permission denied`.
* **Fix:** Strip attributes before updating:
  ```bash
  attrib -r -h "<worktree>/.git"
  ```
  In Python:
  ```python
  import subprocess, os, stat
  subprocess.call(["cmd.exe", "/c", "attrib", "-r", "-h", git_pointer_path])
  os.chmod(git_pointer_path, stat.S_IWRITE | stat.S_IREAD)
  ```

### 3. Bidirectional Backlink Synchronization
When moving both the main repository and worktrees:
1. In `<main-repo>/.git/worktrees/<name>/gitdir`, write the new absolute path to `<new-worktree>/.git`.
2. In `<new-worktree>/.git`, write `gitdir: <new-main-repo>/.git/worktrees/<name>`.
3. Run `git worktree repair`:
   ```bash
   git -C "<new-main-repo>" worktree repair
   ```

### 4. Handling Locked Directories (Windows In-Use Locks)
If background processes (IDEs, CLI sessions, language servers) have an open handle or current working directory locked to an old directory path:
* **Symptom:** `PermissionError: [WinError 32] The process cannot access the file because it is being used by another process`.
* **Fix:** Create a Windows Directory Junction (`mklink /J`) from the legacy path to the new canonical path (or vice versa).
* **Shell/Escaping Pitfall:** Invoking `mklink /J` directly inside bash or MSYS shells often fails with `The filename, directory name, or volume label syntax is incorrect` due to backslash translation. Always run it via Python `subprocess` with raw Windows strings:
  ```python
  import subprocess
  subprocess.check_call(["cmd.exe", "/c", "mklink", "/J", r"D:\PROJECTS\link", r"D:\PROJECTS\target"])
  ```
  This satisfies the running process while establishing the clean new path without requiring process termination.

### 5. Verification Checklist
Run verification on the main repository:
```bash
git -C "<repo>" worktree list
```
* Confirm all worktree paths match their new canonical `.worktrees/` locations.
* Ensure **zero** worktrees display the `prunable` flag.
* Verify `git fetch` succeeds on origin to confirm remote tracking is intact.

### 6. Glitched Thumbnail/Cache Directory Cleanup
External tools (Blender, file managers, thumbnail generators) can dump glitched cache folders (often non-ASCII/unicode names containing solely `.thumbnails`) directly into project roots.
* **Scan and prune:** Before finalizing moves, scan for folders containing only `.thumbnails` or glitched characters (`ord(c) > 127`) and remove them with `shutil.rmtree` so they do not pollute project listings.
