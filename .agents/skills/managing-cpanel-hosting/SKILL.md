---
name: managing-cpanel-hosting
description: Use when touching the Corllenium Siege hosting - checking whether the live site or API is up, deploying or restarting the Node.js app, reaching the PostgreSQL database, opening an SSH session or tunnel, calling the cPanel API, managing SSH keys or GitHub secrets, or when a task mentions cPanel, Passenger, dev-environment.site, corllenium-api, the server, or production
---

# Managing the cPanel hosting

## Overview

One cPanel account hosts everything: the site, the Node.js app and PostgreSQL. "The API", "the Node app" and `corllenium-api` mean the same thing.

The facts below were measured. **Anything not listed is unknown: measure it, do not fill the gap from general cPanel knowledge.**

On hosting, database and secrets this skill and `CLAUDE.md` override the design spec and the P0a plan, which still describe Supabase, static-only hosting, `.env.deploy.local` and the address `corllenium.ai`.

## Verified facts

Measured on 2026-10-01 unless the row gives another date.

| What | Value | Verified by |
|---|---|---|
| Host | iFastNet shared hosting, server `sv70.ifastnet.com` (IP `82.163.176.197`), site address `185.2.168.30`. When `185.2.168.30` drops externally, connect via `sv70.ifastnet.com` | cPanel API; outside ping/probe on 2026-10-02 |
| cPanel | `https://dev-environment.site:2083` or fallback `https://sv70.ifastnet.com:2083`, account `devenvir`, home `/home/devenvir`, shell `/bin/bash` | Preflight report; login test |
| Project Root | Unified at `/home/devenvir/corllenium/` (`app/`, `data/`, `web/`, `logs/`, `backups/`). Symlink `/home/devenvir/corllenium-api -> corllenium/app`. There is no `~/corllenium-data`: the app's `dataDir` default resolves to `~/corllenium/corllenium-data` | Consolidated 2026-10-02; `ls` on the host and `server/config.ts` on 2026-10-31 |
| Live site | `https://corllenium.ai.dev-environment.site/`, valid certificate. In cPanel the site appears under the name `corllenium.ai` (an addon domain); the address above is the one it answers on. `corllenium.dev-environment.site`, without `.ai`, does not exist | Fetch; cPanel `DomainInfo`; DNS lookup on 2026-10-02 |
| HTTPS | Plain `http://` is answered with a 301 to `https://`. That is cPanel's "Force HTTPS Redirect", switched on through UAPI `SSL::toggle_ssl_redirect_for_domains` (`domains=corllenium.ai.dev-environment.site`, `state=1`); it took about a minute to apply | Fetched before (200) and after (301) on 2026-10-02 |
| `corllenium.ai` | An addon domain in cPanel but **not registered**. Never use it as an address | Registry lookup returned 404 |
| Node.js app | CloudLinux Node.js Selector (not cPanel's Application Manager). Root `/home/devenvir/corllenium-api`, startup file `app.js`, Node 24.21.0, Passenger 6.1.8. Up to 4 apps allowed. Passenger loads `app.js` as CommonJS and takes over its first `listen()` call; the file must call `listen()` exactly once | Owner's screenshot; response header; preflight; the running app |
| Where the app answers | The site root, but only for paths with no file there. The document root is `~/corllenium/web`: Apache answers an existing file directly, in any URL spelling, before Node runs. So a guard in `app.ts` protects nothing while a copy sits in the document root. Everything else, including 404s and `/api`, reaches the app | Response headers on 2026-10-31: no `X-Powered-By` on existing files, `Phusion Passenger` on a 404 |
| What runs there | The dashboard: one bundle, `app.js`, serving the pages and `/api`. `GET /api/health` answers `{app, sha, db}`, where `sha` is the commit of the build that is **running** | Deployed and fetched on 2026-10-02 |
| Deploying | Copy files over SSH into the app root, then `touch tmp/restart.txt`: the new code answers within seconds. Files of earlier builds stay in `public/`; nothing removes them | Real build deployed on 2026-10-02: 133 files in `public/`, 136 after the next build |
| What the app sees of a request | Every connection comes from loopback. `x-forwarded-for` and `x-real-ip` both carry the client's address, **unless the client sends its own `X-Forwarded-For`: that value replaces both**. A client-sent `X-Real-IP` is overwritten. `x-forwarded-proto` arrives as `https, https` | Header dump on the host, 2026-10-02. From outside the host, 60 of 60 sign-ins naming made-up addresses got past a per-address limit |
| Requests at the same moment | 20 sent together all reached the app. Of 45 sent together, 30 reached it and 15 were answered **HTTP 508** by the host | Sent from the host, 2026-10-02 |
| SSH | Port **27015**, user `devenvir`, host `dev-environment.site`. Host key pinned in `deploy/known_hosts` (ED25519 `SHA256:qKItIVHX…`) | Logged in |
| SSH keys | This PC: `~/.ssh/corllenium_siege_ed25519` (registered as `corllenium_siege_pc`). GitHub Actions: `~/.ssh/corllenium_siege_ci_ed25519` (registered as `corllenium_siege_ci`, stored as repository secret `DEPLOY_SSH_KEY`). Neither is this PC's default key, so `ssh` needs `-i` | Both logged in |
| Server tools | `rsync`, `tar`, `git` 2.48, `psql` 13.23, `cloudlinux-selector`, `curl` | SSH session; `curl` used there on 2026-10-02 |
| Database | PostgreSQL **13.23**, database `devenvir_Corllenium`, user `devenvir_Corllenium_Access` (attached with all privileges, may create tables). Listens on `127.0.0.1:5432` and the socket `/var/run/postgresql`. Locale `C.UTF-8`; its `lower()` turns `İ` (U+0130) into `i`, which JavaScript's `toLowerCase()` does not | Query through the tunnel; locale and `lower()` on 2026-10-02 |
| Remote PostgreSQL | **Cannot be enabled from cPanel**: its API has no remote-host function for PostgreSQL. Use the SSH tunnel | cPanel's API specification |
| cPanel API | Token works for UAPI and for API 2. `PassengerApps` is refused ("You do not have the feature") | Calls made |
| GitHub | `Corllenium/Corllenium-Siege`, private. Reached with the token in `.env.local` (`SIEGE_GITHUB_TOKEN`); this PC's own `gh` login cannot see it, and neither can the desktop app's pull-request panel, which uses that login | Pushed three branches; the panel answered "Not Found" on 2026-10-02 |
| CI/CD | Workflow `CI/CD` (`.github/workflows/ci.yml`) checks every pull request and every push to `main`: lint, types, tests, browser smoke tests, secret scan. Its deploy job runs only on `main`, and GitHub's runners reach SSH port 27015: the first merge was live 3 minutes 40 seconds later (checks 2 min 16 s, deploy job 16 s) | Runs on pull request 1 and run 36949882146 on `main`, 2026-10-02 |
| Secret scan | gitleaks **8.30.1**, pinned in the workflow. The action's own default (8.24.3) ignores the `[[allowlists]]` block of `.gitleaks.toml` and reports two public keys in the history | The action's command run with both versions, 2026-10-02 |
| FTP | **Not usable from this PC.** Login works, but about 5 in 6 file transfers are reset. Cause: this PC's connections leave its internet provider through a pool of public addresses (5 seen in 20 connections), and the server refuses a data connection that arrives from a different address than the login. The server itself is fine (transfers work when run on the host), and so is the client (identical code succeeds when the addresses happen to match). The FTP account lands in `/home/devenvir/corllenium.ai.dev-environment.site`. Use SSH or SFTP instead | Echo service across ports; six identical attempts (1 passed); listing run on the host |
| This PC | `ssh` and `tar` available; `psql` and `rsync` are **not** | Ran them |
| GitHub | Check the target project's current `origin`, `gh` authentication and repository permissions before a push; the Siege planning dashboard's recorded origin is `Corllenium/Corllenium-Siege-Planning-Dashboard`. Use the environment wrapper only if the active authentication requires it. | Git remote and repository permission probes; recheck before release |

## Not known yet

The account's memory and process limits, beyond the HTTP 508 above; what a stopped or crashed app returns.

## Procedures

Run these from the repo root, in Git Bash. `SSHOPTS` is shorthand used in this file only: set it as a shell variable to the options below, or paste them in its place.
`-i ~/.ssh/corllenium_siege_ed25519 -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=deploy/known_hosts`

On this PC a hook refuses a shell command that prints a fetched page. To read a body, run `fetch(url)` in the tool `mcp__plugin_context-mode_context-mode__ctx_execute` (language `javascript`) and print what you need; for the status alone, `curl -s -o /dev/null -w '%{http_code}' <url>` is allowed.

| Task | Do this |
|---|---|
| Is it up? | Fetch `https://corllenium.ai.dev-environment.site/`: up means HTTP 200 with the header `x-powered-by: Phusion Passenger`. Fetch `/api/health`: it names the running commit and says whether the database answers. Keep the output as evidence |
| Run a command on the server | `ssh $SSHOPTS -p 27015 devenvir@dev-environment.site '<command>'` |
| Deploy | A merge to `main` is deployed by the workflow; a push to any other branch deploys nothing. By hand: commit and push first, so that the commit the site will name exists on GitHub, then in `dashboard/` run `GITHUB_SHA="$(git rev-parse HEAD)" npm run build && npm run server:build` (the id is read while the pages are built; `server:build` only copies them), then `bash deploy/deploy.sh` from the repo root. It copies the build, restarts, and waits until `/healthz.json` **and** `/api/health` name that commit. A build without a commit id is refused |
| Read a CI run | `… -- gh run list --repo Corllenium/Corllenium-Siege --limit 3`, then `… -- gh run view <run id> --repo Corllenium/Corllenium-Siege`. The log of a failed job: `… -- gh api repos/Corllenium/Corllenium-Siege/actions/jobs/<job id>/logs` (`…` is the wrapper of "Use GitHub" below) |
| Scan for secrets as CI does | `docker run --rm -v "<repo>:/repo" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --config /repo/.gitleaks.toml --redact --log-opts="--all"` |
| Restart only | `ssh … 'touch ~/corllenium-api/tmp/restart.txt'` |
| Reach the database from this PC | Open the tunnel `ssh $SSHOPTS -p 27015 -N -L 127.0.0.1:5433:127.0.0.1:5432 devenvir@dev-environment.site`, then connect to `127.0.0.1:5433` with the `SIEGE_DB_*` values from a Node script using the `pg` library. Close the tunnel afterwards |
| What does the account offer? | `npm --prefix dashboard run preflight` (read-only) |
| Call the cPanel API | UAPI: `callUapi` in `dashboard/tools/cpanel/preflight.ts`. API 2: `callApi2` in `dashboard/tools/cpanel/api2.ts`. Both take the token from `.env.local` through `loadConfig(parseEnvFile(...))` |
| Authorize another SSH key | `node dashboard/scripts/cpanel-authorize-key.mjs <name> <file.pub>` (public half only) |
| Use GitHub | Prefix the command: `node dashboard/scripts/with-env.mjs SIEGE_GITHUB_TOKEN=GH_TOKEN -- gh …`. To push: `… -- git -c credential.helper= -c "credential.helper=!gh auth git-credential" push origin <branch>` |
| Set a GitHub secret from a file | `node dashboard/scripts/with-env.mjs SIEGE_GITHUB_TOKEN=GH_TOKEN -- gh secret set NAME --repo Corllenium/Corllenium-Siege < file` |
| Run any command that needs a private value | `node dashboard/scripts/with-env.mjs NAME_IN_FILE=NAME_FOR_COMMAND -- command`. Names are listed in `.env.example` |
| Read a CI run | Determine the repository from the current `origin`, then use `gh run list --repo <owner/repo> --limit 3` and `gh run view <run-id> --repo <owner/repo> --log-failed`; use the wrapper in "Use GitHub" if the active authentication requires it. Check the workflow's current commit and skipped jobs as well as failures. |
| Set a GitHub secret from a file | `node dashboard/scripts/with-env.mjs SIEGE_GITHUB_TOKEN=GH_TOKEN -- gh secret set NAME --repo <owner/repo> < file` after verifying the repository and authorization. |

## Deployment checks

For an existing deployment, read the Hub and target project's current setup references, then probe the already-authorized SSH route, repository access and live health before requesting credentials or setup details. Treat an explicit request to deploy as the user's intent to publish, not as reluctance to push: proceed through permitted preparation and verification without repeatedly asking the same question. Inspect the full PR diff against its current base, including inherited feature commits, before describing release scope; compare the exact CI head and distinguish failed, skipped and passed checks. If blocked, state the concrete failed check and the smallest decision or source needed, then continue independent authorized work; distinguish a deployed result from a prepared build. Preserve separately required approval gates.
Before selecting a deployment source, compare the checkout's dirty state and worktrees, the current remote branch tips (`git ls-remote origin`), and `/api/health`. Inspect relevant feature branches as well as `main`: a branch may contain both newer pipeline work and studio changes missing from another checkout. Compare each user-identified feature's source and route against the candidate, using `git merge-base --is-ancestor <feature-commit> <candidate>` and targeted diffs; a preserved status feed or model asset does not prove the newer UI that reads it is included. Reconcile omitted features before release instead of shipping an older interface alongside newer data. For static pages, inspect the HTML actually served and the asset hashes it references; a running API build SHA does not prove the provenance or completeness of separately served static files. Classify candidate/live differences by path, content and affected functionality rather than treating the number of changed hashed build files as proof of regression: normal rebuilds can change many outputs. Treat a nonmatching baseline chunk hash as evidence of different bytes, not conclusive proof that the source or behavior differs; compare build configuration, module dependencies and affected routes as well. Do not overwrite a content-hashed chunk in place: existing HTML and caches may still refer to its original bytes. Trace unknown live source and exact references before replacing them, and preserve existing models, floor-plan outputs, records and live status. Never deploy an older checkout wholesale merely because its local build passes; treat inventory and reconciliation as unfinished until independently verified.
Build and type-check the exact candidate from an isolated clean source snapshot before selecting it for deployment; a feature branch can include newer work yet depend on imports or API changes from another checkout. If the clean build fails, trace the symbol and callers, then search existing history and branches (for example `git log --all -S '<symbol>' -- <path>`) as well as dirty source before proposing new functionality; compare the exact implementation and obtain any scope approval required to reconcile it. Preserve the owner's requested boundary and retest the resulting candidate without overwriting other work; do not label it deployable from ancestry or another checkout's passing build. Do not promise an imminent restart until the candidate and preservation checks pass; tell the owner what is blocked and keep the existing site untouched.

## Rules

- **Read first, change second.** Creating, renaming or deleting anything on the host, and any DNS or SSL change, is something the owner asked for or confirmed. Say what will change before changing it.
- **Never leave the live site in a temporary state.** The owner watches the site and the cPanel panel. Before replacing or stopping what the site serves, even for a minute (a diagnostic `app.js`, an experiment), say in chat what they will see and for how long. Make the change, the measurement and the restore **one script that runs on the host** (`ssh $SSHOPTS -p 27015 devenvir@dev-environment.site 'bash -s' < script`), with `trap restore EXIT HUP TERM` set before the change, where `restore` puts the real file back, restarts the app and ends with `exit`. A failed step, a dropped connection or a turn cut off in the middle then still restores the site. Then show that the real build is back (`/api/health`). Prefer a measurement that leaves the running app alone.
- **The owner decides a merge.** A merge to `main` goes live within minutes. Open the pull request, show what was verified, and ask; merge only after the owner says so for that pull request. The session's own safety check refuses a merge nobody approved.
- **Never read `.env.local`, and never ask for a secret in chat.** To see which lines are filled, print each name with "filled" or "blank" only. Never print, log or commit a private key.
- **Never delete or overwrite `server.env` or `tmp/` in the app root** during a deploy.
- **A new fact goes in the table with how it was verified.** A guess does not go in the table. When a fact here turns out wrong, correct the row and its date.

## Common mistakes

| Mistake | Reality |
|---|---|
| Using `corllenium.ai` or `corllenium.dev-environment.site` | The first is unregistered, the second does not exist. The site is `corllenium.ai.dev-environment.site` |
| Testing the site over `http://` | It answers 301 to `https://`. Use `https://` |
| Assuming the API lives only under `/api` | The Node app owns every path on the site |
| `ssh` without `-i` | The project keys are not default keys; login is refused |
| Connecting to PostgreSQL at the server's public address | Not reachable; use the tunnel |
| Running `psql` or `rsync` on this PC | Not installed. Use Node with `pg`, and `tar` over `ssh` |
| Managing the app with cPanel's `PassengerApps` API | Refused on this account; the app belongs to CloudLinux's selector |
| Deploying over FTP, or "fixing" FTP with encryption settings | The failures come from the internet provider's address pool, not from TLS. SSH is the verified route |
| Following the spec's Supabase or static-hosting sections | Superseded on 2026-10-01; see `CLAUDE.md` |
| Resting a security decision on the client's address (`X-Forwarded-For`, `X-Real-IP`, the socket) | The client chooses it by sending its own `X-Forwarded-For`. Use it as a hint, beside a limit that does not depend on it |
| Taking a matching `healthz.json` as proof of a deploy | It is a plain file: the process of the previous build serves it too. `/api/health` must name the commit |
| Building for a hand deploy without `GITHUB_SHA` | The build is labelled `dev` and `deploy.sh` refuses it |
| Reading HTTP 508 as a broken app | It is the host refusing requests that arrive together, before the app sees them |
| Comparing a typed email in SQL with `lower()` | The database folds letters JavaScript does not. Fold with `emailKey` in `dashboard/server/db.ts`, never in SQL |
| Extracting `out/_next` and `out/pipelines` into `~/corllenium/web` without removing old `__next*` RSC files | Leftover flat `__next.!KGRhc2gp.*.txt` files from earlier builds stay alongside the new `__next.!KGRhc2gp/` directory and cause client-side route navigation to serve stale JS chunks and cached asset URLs. Run `rm -rf ~/corllenium/web/pipelines/floorplans/__next* ~/corllenium/web/pipelines/__next*` before extracting |
| Updating static floorplan PNGs without refreshing PostgreSQL stored blobs or quantizing thumbnails | Upload quantized PNGs (`600x600` `MEDIANCUT` 32 colors, `<120 KB` so multi-card galleries do not hit FastCGI bandwidth throttling) to both `~/corllenium/web/floorplans/<UNIT>` and `~/corllenium/app/public/floorplans/<UNIT>`, bump the `?v=` cache-busting query string across `FloorplanPipelineView.tsx`, `FourOutputsBoard.tsx`, and `api.ts`, and `POST /api/floorplans/units/<UNIT>/generate` (`{"executionRoute":"cad-deterministic"}` with headers `User-Agent: Mozilla/5.0` and `x-siege-request: 1`) so PostgreSQL updates `imageSha256` |
| Deploying only to `~/corllenium/app/public/` without mirroring to `~/corllenium/web/` or pushing to `origin/main` | cPanel serves static routes and public JSON/model files from `~/corllenium/web/` while Passenger runs `~/corllenium/app/`, and `.github/workflows/ci.yml` runs `deploy/deploy.sh` on every push to `main`. Always mirror `cp -rf ~/corllenium/app/public/. ~/corllenium/web/` on deploy, exclude live background status files (`--exclude='public/building-repair-status.json'`) in `deploy/deploy.sh`, and push dashboard commits to `origin/main` so CI never overwrites live state |
| Leaving `http://127.0.0.1:4180` tabs open in `desktop_preview` or sharing localhost links after deploying | The owner expects to inspect the live production deployment (`https://corllenium.ai.dev-environment.site/...`), not local preview servers. As soon as a deploy finishes, close any `127.0.0.1` tabs in `desktop_preview` (`action='close'`), open the live `https://corllenium.ai.dev-environment.site/<route>` URL in `desktop_preview`, and link only the live production URL in chat |
| Leaving stale `__next*` RSC files after a static rollout | Old flat RSC files can shadow newer route data. Inventory the exact route files and references in both static roots, back up affected paths, and remove or replace only verified stale files as part of an authorized rollback-protected deployment; never run a blanket wildcard deletion against production. |
| Treating static floorplan PNGs as the entire asset record | Inspect both served directories, cache keys and PostgreSQL asset metadata before selecting an update path. Preserve originals and existing records; validate any thumbnail derivation separately. A generation POST is a state-changing operation, not a readback: inspect its current implementation and require the applicable scoped authorization before using it. Verify the exact asset and record after an approved update. |
| Assuming one app directory or a build SHA represents the entire production site | Check which HTML and static files are served from `~/corllenium/web/` versus `~/corllenium/app/public/`, and inspect the current deployment script before changing either. Compare the exact candidate with live files and protect runtime status and existing assets; a blanket copy can overwrite newer production state. Follow the project's explicit merge and deployment approval gates. |
