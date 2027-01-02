# v2 Plan: FastAPI + React on the Jetson

v2 replaces the Streamlit page with a FastAPI + React app that runs all the time on a Jetson Orin Nano. Anyone on the home network can open it and sign in. The model, features and predictions stay the same. v1 is described in [PLAN.md](PLAN.md) and [SPEC.md](SPEC.md). Outputs are analytical estimates, not betting advice.

_Status: phases 1 to 4 are done, and phase 5 has started; see [STATUS.md](STATUS.md). Built from `main` only._

## Done when
1. A phone or laptop on the home network opens the app by name, signs in, and does everything the v1 dashboard does.
2. The Jetson serves it and runs the scheduled updates with no other computer on, including after a reboot or power cut.
3. The Jetson gives the same features and predictions as v1 from the same data.
4. Every v1 line, prediction and grade has moved over.
5. One command releases a version, and one undoes it. A backup has been restored for real.

**Not included:** access from outside the home, separate user accounts, a sportsbook feed, model or feature changes.

## Decisions
| Topic | Choice | Why |
|---|---|---|
| Backend | FastAPI, one process | It can own the database, which removes v1's file-lock conflicts |
| Frontend | React, TypeScript, Vite, Tailwind, TanStack Query, React Router, Recharts | Extends the upgrade path in [TECH_STACK.md](TECH_STACK.md) |
| Serving | FastAPI also serves the built React files | One address and one container; no CORS or separate web server |
| Storage | Keep DuckDB | One household and a small database; PostgreSQL would add work and no benefit |
| Packaging | Docker Compose, built on the Jetson from a git tag | Docker is already running there. No image registry to sign in to |
| Python | 3.12 in the container | `uv.lock` picks a different scikit-learn on 3.11, and the saved model came from 3.12 |
| Schedule | Inside the app, same Eastern times as v1 | Updates, line saves and the Refresh button share one queue |
| Sign-in | One shared household password | See [Sign-in](#sign-in) |
| Streamlit | Kept until v2 passes the parity checklist, then deleted | v1 stays usable throughout |

## How it fits together
```
Phone / laptop ──HTTP──> Jetson: one container
                          FastAPI
                          ├─ /            React files
                          ├─ /api/*       sign-in required
                          ├─ scheduler ─> update job (one at a time)
                          └─ DuckDB, models, backups (folder on the SSD)
```

### Code layout
| Path | Holds |
|---|---|
| `src/wr_props/services/` | What `app/queries.py` and `app/dashboard.py` compute today, with no UI code |
| `src/wr_props/api/` | Routes, response types, sign-in, job runner |
| `src/wr_props/{ingest,features,models,scheduler,db}/` | Unchanged in purpose |
| `web/` | React app |
| `deploy/` | `Dockerfile`, `compose.yaml`, scripts to release, roll back, restore and set the password, and the PC's backup copy |

### API
| Route | Purpose |
|---|---|
| `POST /api/login`, `POST /api/logout`, `GET /api/session` | Sign-in |
| `GET /api/status` | Data freshness and the last run's messages |
| `GET /api/weeks` | Seasons, weeks and the default week |
| `GET /api/weeks/{season}/{week}/receivers` | The week's WRs with matchup, line, prediction and result |
| `GET /api/games/{game_id}/receivers/{player_id}` | Game log, averages, injury and roster status |
| `GET .../estimate?line=5.5` | What-if estimate; saves nothing |
| `PUT`, `DELETE .../line` | Save or remove a manual line, then rescore |
| `POST /api/lines/import` | CSV file as the request body (5 MB limit), with skipped rows listed |
| `POST /api/updates`, `GET /api/updates/current` | Start an update and follow it |
| `GET /api/track-record/{season}` | Graded predictions, metrics, backtest summary |
| `GET /healthz` | For Docker; no sign-in and no data |

Times are sent as UTC with a `Z` and shown in Eastern. A missing line stays `unpriced`. Every error is `{"detail": "one sentence"}`. TypeScript types are generated from the API's schema, and CI fails if they are out of date.

To try it on the test copy, build the pages and start the app, then open http://localhost:8000:

```powershell
npm --prefix web ci
npm --prefix web run build
uv run --no-sync wr-props set-password
uv run --no-sync --env-file .env wr-props serve --no-schedule --data-dir data/v2-test/data --model-dir data/v2-test/models
```

After changing a route or response type, run `uv run --no-sync python scripts/export_openapi.py` and `npm --prefix web run types`. For live reloading, run `npm --prefix web run dev` next to the app.

Without `--no-schedule` it also runs the scheduled updates. If one was missed while the app was off, it runs at startup.

### Database rules
- The app process is the only one that opens the live database. Today the code mixes read-only and writing connections, which DuckDB refuses within one process, so `db/store.py` gets one shared database object and every caller uses it.
- Reads run side by side. Writes take turns behind one lock, held only while writing and never during a download, so a line can be saved while an update is downloading.
- Table creation and migrations run once at startup, with a stored schema version.
- Command-line jobs that need the live database, such as `train`, run with the app stopped. The release scripts handle this.

### Sign-in
- One shared password. Everyone who signs in can view, save lines, upload and refresh.
- Only an Argon2 hash is stored, in an `.env` file on the Jetson that git ignores. `wr-props set-password` creates it.
- Signing in sets a 30-day `HttpOnly`, `SameSite=Lax` cookie. Changing the password signs everyone out.
- Repeated wrong passwords are slowed down. Requests that change data must come from the app's own address.
- **Limit:** home-network traffic is plain HTTP, so another device on the network could in theory read the password. Use one that is not used anywhere else. HTTPS would need a certificate installed on every device; it can be added later with Caddy or Tailscale.
- Never forward the port on the router.

### Address
The app is at `http://<jetson-name>.local`, on port 80, which was free on 2027-01-02. The Jetson already announces its name on the network. Reserve its IP address in the router as a fallback for devices that cannot use `.local` names.

## Working in one folder
The scheduled v1 task and the dashboard run whatever is checked out here, so:
- Do v2 work on `dev/v2-enhancements`, and switch back to `main` at the end of every session. Be on `main` to open the dashboard and save real lines.
- Test only on the copy in `data/v2-test/` (`data/` and `models/` inside it), by passing `--data-dir` and `--model-dir`. Never run v2 code on `data/wr_props.duckdb` before the switch-over.
- Edit between scheduled runs: every 3 hours from 08:00 to 20:00 Eastern, hourly on Sunday. If one is due, commit and switch to `main` first.
- Keep `uv.lock` changes compatible with v1, because both branches share `.venv`. Run `uv sync --locked` after switching if the lock file differs.
- A backup from before v2 is in `data/backups/`.

## Phases
One or more commits per phase on `dev/v2-enhancements`. Nothing is merged to `main` before the switch-over in phase 6, because the live v1 task runs whatever is on `main` in this folder. Each phase ends with all checks passing and [STATUS.md](STATUS.md) updated.

| Phase | Build | Done when |
|---|---|---|
| **1. Clean up** | The list below, plus a comparison script that proves nothing changed | Features, picks and grades are identical to v1 on a frozen copy of the data, and probabilities agree within 1e-9. The Streamlit page still works |
| **2. Prove the Jetson** | `Dockerfile`; run the pipeline in it on the Jetson against a copy | The same comparison passes on ARM. Time and memory for an update are recorded |
| **3. API** | All routes, sign-in, update job, scheduler | Every route is tested, including signed out. Two refreshes at once produce one run. Lines saved by two clients at once are both kept |
| **4. React** | The pages below | The parity checklist passes at 390 and 1280 pixels wide, in light and dark |
| **5. Deploy** | Compose, backups, release and rollback scripts, trial run beside v1 | The network checklist passes, and scheduled updates succeed for three days |
| **6. Switch over** | Turn off the Windows task, move the live data, merge to `main` by pull request, delete Streamlit and Plotly, rewrite the README and user guide | The Jetson is the only live copy, and `v2.0.0` is tagged |

Phase 2 comes early because a numeric difference on ARM is the finding most likely to change the plan.

### Cleanup list (phase 1)
| Where | Problem | Change |
|---|---|---|
| `app/dashboard.py` (573 lines) | Pricing rules, saving and page layout are mixed | Move rules and actions to `services/` |
| `app/queries.py` (301 lines) | SQL, calculations and text formatting are mixed | Split into `services/` modules with typed results |
| `db/store.py` | Creates tables on every writing connection; no schema version | Shared database object, migrations at startup |
| `ingest/lines.py`, `models/grid.py` | The line range is defined twice | Define it once |
| `models/artifact.py` | Three files, only one swapped in safely | Save each model in its own folder and switch in one step; keep the last one |
| `models/pipeline.py` | A rejected backtest overwrites the report of the model in use | Write it to a separate file |
| Settings | Paths come from environment variables in one place and flags in another | One typed settings module |
| Logging | `print` to a file | Standard logging to the console, which Docker rotates |

Leave the feature and model code alone otherwise. It is tested, and it is where a silent change would do the most harm.

### Pages (phase 4)
| Page | Content |
|---|---|
| Sign in | Password only |
| Week | Sortable list of every WR with line, pick, probability and tier; filters for team, kickoff and name. New in v2: v1 shows one WR at a time |
| Receiver | Prediction card, line entry with live what-if, game-log chart with the line, last-five strip, averages |
| Track record | Metrics with sample sizes, graded picks, backtest summary |

Every page has its own URL. The top bar keeps the freshness badge and Refresh, and the disclaimer is on every page.

**Parity checklist:** season, week, team and kickoff filters · what-if, save and remove line · whole-number lines and push chance · CSV upload with skipped rows · worst odds, edge and tier · frozen and graded games · `unpriced`, `void` and off-season states · injury status with fetch time · track record · refresh with warnings.

## Running it
- **Start:** Compose restarts the app after a crash or reboot. A health check covers the API and database.
- **Limits:** the Jetson also runs other services and has about 7 GB of memory. An update used at most 560 MiB in phase 2 and succeeded under a 1 GiB limit. Start from 1 GiB, and measure again in phase 5 with the API running. v2 does not use the GPU and does not touch the other services.
- **Backups:** the app makes one in `data/backups/` after the first update each day that scores anything, keeping 14 daily and 8 weekly. A failed backup shows as a warning in the app. A weekly copy goes to the Windows PC, because lines, predictions and grades cannot be downloaded again. Models are not in the backup; `wr-props train` makes them again.
- **Release:** `deploy/release.sh v2.x.y` builds the tag, stops the app, saves the database, starts the new version and checks health. If the check fails, the version and data from before come back by themselves.

### Commands
Run these on the Jetson, in the checkout of this repo. It also holds `data/`, `models/`, `.env` and `.release` (the running and the previous version), which git ignores.

| To | Run |
|---|---|
| Set or change the password | `deploy/set_password.sh` |
| Release a tag, such as `v2.0.0-rc.1` for the trial | `deploy/release.sh v2.0.0-rc.1` |
| Go back to the version before | `deploy/rollback.sh` |
| Load a backup | `deploy/restore.sh data/backups/FILE` |
| See the log | `docker logs --tail 100 wr-props` |

Each saves the database first, except `set_password.sh`. Those copies have `-before-` in their names and are never deleted automatically. If a script is interrupted and the app stays down, run it again.

On the PC, `deploy/copy_backup.ps1` copies the newest daily backup from the Jetson. With `-Register` it does so every week.

For a first installation, copy a database to `data/wr_props.duckdb` and the models to `models/`, set the password, then release.
- **CI:** the v1 checks, plus frontend lint, types and tests, a few browser tests, and an ARM image build.

### Network checklist (phase 5)
- [ ] A phone and a second computer open the app by name and sign in
- [ ] A WR loads in under 2 s on the phone
- [ ] A line saved on one device appears on the other
- [ ] The app stays usable during an update
- [ ] It comes back by itself after the Jetson is rebooted
- [ ] `/api` returns 401 when signed out
- [ ] A phone on mobile data cannot reach it

### Switching over (phase 6)
1. Choose a day with no kickoffs, because predictions freeze at kickoff.
2. Turn off the `WR Props Daily` task on the PC and wait for any update to finish.
3. Copy `data/wr_props.duckdb` and `models/` from this folder, the only live copy.
4. Compare row counts for lines, predictions and grades, then start v2 and run an update.
5. Merge `dev/v2-enhancements` to `main` by pull request. Do this only after step 2.
6. Keep that v1 database and the `v1.0.0` tag until two weeks of updates have succeeded. To go back, check out `v1.0.0` in this folder, turn the task on again and re-enter any lines saved since.

Never let both copies accept lines at once, because they cannot be merged automatically.

## Risks
| Risk | Response |
|---|---|
| Predictions differ slightly on ARM | Settled in phase 2: no pick changed, and the largest gap was 5.6e-16 |
| The season ends in February, before v2 is well used | Replay past weeks on a copy; v1 covers the rest of this season |
| The Jetson runs short of memory when other services are busy | Memory limit, and a failed update keeps the older predictions |
| The live v1 task runs from this folder, so unfinished v2 code here would reach it | Follow [Working in one folder](#working-in-one-folder) |
| Two frontends to maintain during the build | No new features in Streamlit from phase 1 on |

## Settled questions
Answered by the user on 2027-01-02:
1. One shared password is enough, with no view-only access. There is one user, who mainly wants to sign in from a phone at home.
2. Plain HTTP on the home network is acceptable for now.
