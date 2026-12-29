# Ryan's Agents

A collection of AI agents. Currently home to one: the **Kitchen Agent**.

## Agents

### Kitchen Agent

An AI-powered meal planning and kitchen management app. Chat with the agent to plan meals, find recipes, and build grocery lists — then track what you actually have with the pantry manager.

## Stack

| Layer | Tech |
|---|---|
| Backend | Python 3.15, FastAPI, Anthropic SDK (`claude-opus-4-7`) |
| Frontend | Next.js 16 (App Router), React 19, Tailwind CSS v4, Vercel AI SDK v6 |
| Database | PostgreSQL 17 — Aurora Serverless v2 in production, a container locally |
| Database auth | RDS IAM tokens in production (no stored password); password locally |
| Migrations | Alembic, hand-written SQL, applied as a separate deploy step |
| Package managers | `uv` (backend, cli), `pnpm` (frontend) |
| Automation | Dagger; `just` for host operations |

Checks, production builds and CI run through [the Dagger pipeline](docs/dagger.md).
Start with `dagger check`; `dagger generate -y` applies Ruff fixes and refreshes module clients.

## Prerequisites

- [just](https://github.com/casey/just)
- [uv](https://docs.astral.sh/uv/)
- Node.js 26 (use `nvm` — `frontend/.nvmrc` is included)
- pnpm (the exact standalone version is pinned in `frontend/package.json`)
- [Socket Firewall](https://socket.dev/docs/socket-firewall) (`sfw`)
- Docker — runs the local Postgres, and the one the tests start
- [Nix](https://nixos.org/download/) — `nix develop` supplies the pinned Dagger CLI and pipeline tools
- An Anthropic API key

## Python workspace

The backend (`agents`) and CLI (`safari-history-export`) are uv workspace members.
They share the root `uv.lock`, `.python-version`, and development `.venv`; each
member declares its own dependencies in its `pyproject.toml`.

The root `pyproject.toml` sets the minimum uv version with `tool.uv.required-version`.
CI installs the lowest matching version, and Renovate updates that floor together
with the Docker builder's uv image. Newer local and Renovate-runner versions are
accepted. Run `uv self update` to upgrade your local installation (or use your
package manager if it manages uv).
New Python dependency releases wait one hour before resolution; Renovate uses the
same window when proposing uv upgrades.

## Dependency updates and installation

Renovate waits eight hours for npm releases and one hour for Python releases,
matching `frontend/pnpm-workspace.yaml` and the root `pyproject.toml`. Both package
managers also enforce those windows for transitive dependencies. Renovate bumps
manifest version floors and regenerates the lockfiles together; for pnpm this
avoids `update --no-save`, which conflicts with its strict release-age policy.
Weekly lockfile maintenance refreshes transitive dependencies under the same
package manager policies. A release can still wait longer if one of its
dependencies is too new.

Use `just frontend-install`, `just backend-install`, and `just cli-dev-install`
for local installs through Socket Firewall. CI runs protected installs inside
Dagger containers. Renovate's hosted runner generates candidate lockfiles; CI then checks
their installs through Socket before merge. Socket's malicious-package checks
complement the package managers' cooldowns. Docker builds verify a pinned Socket
binary and run their frozen/locked installs through it as well.

CI reads pnpm's version from `frontend/package.json`; Renovate groups that pin
with the standalone Docker image. The uv minimum and Docker image are grouped
as well. Keep those pairs together when upgrading manually. If an install reports
that uv is below the required version, update uv using its installation method.

## Python workspace commands

```sh
uv sync --locked --all-packages  # Install both members and their dev dependencies
uv run --locked --package agents pytest backend
uv run --locked --package safari-history-export pytest cli
uv add --package agents <dependency>
uv add --package safari-history-export <dependency>
uv lock                        # Refresh the shared lock after manifest edits
```

The existing `just` recipes select the appropriate member. Member-specific syncs
can remove packages used only by the other member; use `--all-packages` when working
on both together. Commit the root lockfile with dependency changes. The old
`backend/.venv` can be removed after migrating; keep `cli/.venv` when using the
manual export recipes below.

The Docker image installs only backend runtime dependencies. `just cli-install`
still creates a dedicated environment with a copied interpreter. Full Disk Access
may come from the launcher, such as Rex Server or your terminal app; a separate Python
grant is generally unnecessary in that case. Avoid granting access directly to the
shared development interpreter. See [the CLI guidance](cli/README.md#full-disk-access).

## Setup

```sh
# Install dependencies
just backend-install
just frontend-install

# Write .env at the repo root from 1Password
just env-sync
```

`just env-sync` reads the `agents.ryandens.com` item for the Google OAuth `client_id`,
`client_secret`, and (optionally) `allowed_emails`, and the `Claude API Key` item for
the Anthropic key (override with `OP_OAUTH_ITEM` / `OP_API_KEY_ITEM`). It generates a
`SESSION_SECRET` on first run and preserves it afterwards, so re-running does not sign
you out.

It also writes `infrastructure/terraform.tfvars`, including the optional Sentry DSN
from the same item's `sentry_dsn` or `dsn` field, and two values `.env` has no
use for: `tailscale_auth_key` and `tailscale_tailnet`. Those come from the same 1Password
item — any field labelled `tailscale_auth_key` / `auth_key` / `authkey` for the key, and
`tailscale_tailnet` / `tailnet` / `tailnet_name` for the tailnet, in a section or not.
Add `tailscale_hostname` too if the node should not be called `agents`. Anything it
cannot find is carried over from the previous `terraform.tfvars` and otherwise written as
a commented-out line, so a rename never silently blanks a working config.

Without 1Password, write the file by hand instead:

```sh
# Generate a random session secret
SESSION_SECRET=$(openssl rand -base64 32)

# Write .env file
cat > .env <<EOF
ANTHROPIC_API_KEY=sk-ant-...
GOOGLE_CLIENT_ID=....apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=GOCSPX-...
APP_BASE_URL=http://localhost:3000
SESSION_SECRET=$SESSION_SECRET
ALLOWED_EMAILS=you@example.com
EOF
```

### How sign-in works

The backend runs the OIDC **authorization code flow with PKCE** as a confidential
client. `/api/auth/login` redirects to Google; Google redirects back to
`/api/auth/callback` with a one-time code; the backend exchanges that code for an ID
token over its own TLS connection to Google using `GOOGLE_CLIENT_SECRET`, verifies the
token (signature, issuer, audience, expiry, and the `nonce` it issued), then drops it
and issues a signed HttpOnly session cookie. No Google token ever reaches the browser,
and the frontend bundle contains no client ID.

For this to work, the OAuth client needs `$APP_BASE_URL/api/auth/callback` registered as
an **authorized redirect URI** — `http://localhost:3000/api/auth/callback` for dev and
`https://agents.<your-tailnet>.ts.net/api/auth/callback` for production, matching the
`app_url` Terraform output. (The old setup needed an authorized *JavaScript origin*
instead; that is no longer used.)

### Who can sign in

`ALLOWED_EMAILS` — a comma-separated list — is the **only** thing restricting access.
An empty value rejects everyone.

This carries the weight because Google will not do it. An app that requests only
`openid`, `email`, and `profile` is [explicitly exempt][audience] from the OAuth consent
screen's Testing-mode restrictions: test users are not required, no unverified-app
warning appears, and consent does not expire after 7 days. So adding or removing people
from the test-user list in the Google Cloud console changes nothing. Restricting by
Google Workspace org (`Internal` user type) is not an option either, since this is an
External client on a personal account.

[audience]: https://support.google.com/cloud/answer/15549945

### Machine access

A script or service account has no browser, so it can never complete the redirect flow
above and never gets a session cookie. `ALLOWED_SERVICE_ACCOUNTS` — also comma-separated,
and **empty by default** — opens a second door for those callers: a Google-signed ID
token presented as `Authorization: Bearer <token>`.

The token must be minted for this app's origin as its audience. That audience check is
what keeps a token issued for some other service from being replayed here:

```python
from google.auth.transport.requests import Request
from google.oauth2 import service_account

creds = service_account.IDTokenCredentials.from_service_account_file(
    "key.json", target_audience="https://agents.<your-tailnet>.ts.net"
)
creds.refresh(Request())
print(creds.token)  # send as: Authorization: Bearer <token>
```

The two lists are kept separate on purpose. `ALLOWED_EMAILS` decides who may *sign in*;
`ALLOWED_SERVICE_ACCOUNTS` decides who may *call the API without signing in*. Putting a
service account in `ALLOWED_EMAILS` grants it nothing, since it will never reach the
callback that consults that list — and adding a colleague to `ALLOWED_EMAILS` does not
quietly mint them a machine credential.

Set it in `.env` for local runs and in `allowed_service_accounts` (a list) for
Terraform. `just env-sync` does not read it from 1Password; it carries whatever is
already in `.env` through to both files, so a hand-set value survives a re-run.

## Running

```sh
just dev
```

Open `http://localhost:3000`. The frontend dev server runs there with hot-reload and
proxies `/api/*` to the backend on `http://localhost:8000`, which runs with
`uvicorn --reload`. Both halves reload on save, and the app sees a single origin — the
same shape as production.

`just dev` also starts the Postgres the backend stores the pantry in, as a container on
`:5432`, waits for it to accept connections, and applies any pending migrations before
the servers come up. The data lives in a Docker volume and outlives the container:

```sh
just db-up      # start it on its own (`just dev` does this for you)
just db-down    # stop it, keeping the data
just db-reset   # throw the database away and start a clean one
just db-psql    # psql shell — or pipe SQL in: echo 'select * from pantry_items;' | just db-psql
```

`DATABASE_URL` in `.env` selects the database; unset, the backend falls back to the same
local container, so nothing has to be configured to get started.

The app does **not** create its own schema. `just dev` applies migrations before starting
the servers; run them by hand with:

```sh
just db-migrate            # apply anything pending
just db-migration-status   # what the database is at, and what exists
just db-migrate-sql        # print the SQL without touching the database
just db-rollback           # back out the last revision
just db-revision "add recipes table"   # new, empty revision to fill in
```

The container publishes Postgres on `127.0.0.1` only. If you have an `agents-postgres`
container from before that change, it kept the port binding it was created with — which
was every interface, with the password `agents` — because `docker start` cannot rebind a
port. Run `just db-reset` once to recreate it, or check with `docker port
agents-postgres` that it says `127.0.0.1:5432` rather than `0.0.0.0:5432`.

To run it exactly as production does, with the static export served by the backend:

```sh
just serve         # builds the frontend into backend/static, serves both on :8000
just docker-run    # or the same thing in the production image, on :8080
```

Both listen on a different port than `just dev`, so sign-in needs a matching
`APP_BASE_URL` — otherwise Google bounces the callback back to `:3000`:

```sh
APP_BASE_URL=http://localhost:8080 just env-sync
```

That value sticks in `.env` for later runs, and `env-sync` prints the redirect URI to
register for whichever base URL is in effect.

## Features

### Chat (`/`)

Conversational interface powered by `claude-opus-4-7`. Ask it to plan meals, suggest recipes, or build a grocery list. Streams responses via Server-Sent Events.

### Pantry (`/pantry`)

Track everything in your kitchen:

- **Three storage locations** — Pantry, Fridge, Freezer
- **Rich item data** — name, brand, category, quantity, unit, purchase date, expiration date, notes
- **14 categories** — Produce, Dairy, Meat, Seafood, Grains, Legumes, Condiments, Spices, Beverages, Snacks, Baking, Canned, Frozen, Other
- **20 units** — weight, volume, count, and container types
- **Expiry badges** — green (fresh), amber (≤ 3 days), red (expired)
- **Category filter pills** — narrow the view without leaving the tab
- Items sorted by expiration date, soonest first

Items live in a single `pantry_items` table in Postgres — Aurora Serverless v2 in
production, a container in development and in tests. `backend/db.py` owns the pool,
`backend/migrations/` owns the schema, and `backend/pantry_store.py` is the only module
that writes SQL — the API layer knows nothing about how any of it is stored.

### Fitness (`/fitness`)

Log strength workouts as individual exercises and ordered sets, including actual
reps, optional targets, load and units, duration, and reported failure. Add or edit
workouts, filter history by exercise, and view basic per-exercise totals. No example workouts are bundled with the production app.

Fitness loads from the server and saves changes immediately while connected.
If a request fails, it keeps workouts and drafts on the phone and retries pending
changes when the VPN/API is reachable. After one connected visit, the cached app
can also open during an outage. The home-screen app opens directly to Fitness.

Use **Body weight** to record weigh-ins in pounds separately from
workouts. **Exercise progress** charts working-set load, reps, or duration over
time; the body-weight view charts weigh-ins with consistent units.

See [the fitness domain model](docs/fitness.md) for assumptions, aggregate
definitions, API routes, and the shared-log access model.

### Browser history (`/api/browser-history`)

`POST /api/browser-history` accepts an array of `SiteVisit` objects — a `timestamp` (with
a UTC offset), a `url`, and an optional `title` — and reports how many were `received`
and how many were `stored`. Visits are deduplicated on (timestamp, url), so re-sending a
day is a no-op and a client can retry without tracking what already landed.
`GET /api/browser-history?limit=100` reads them back, newest first. Both require auth;
the machine path is what the exporter below uses.

Visits live in a `browser_visits` table alongside the pantry, created by migration
`0002`. The deduplication is the table's primary key rather than a check in Python, so
two exporters uploading the same day at once still store it once. That key is
`(visited_at, url_digest)` and not `(visited_at, url)`: a URL may be 8 kB and a btree
entry may not, so the digest — a generated column, `sha256(url::bytea)` — is what makes
a long URL storable at all.

### YouTube Shorts (`/shorts`)

A column per day of how many YouTube Shorts you opened, over the last 7, 30, or 90
days, with today's count led out at the top and the daily average, the busiest day, and
the number of days with none alongside it. Every chart has a table twin behind **Show
table** — the same numbers, without needing to hover or to see colour.

It reads the browser history above; there is nothing extra to install once the exporter
is running. `GET /api/youtube-shorts/daily?days=30&tz=America/New_York` is the endpoint,
and it always answers with exactly `days` entries, zeroes included, so the caller is
never reconstructing a gap.

Each entry also includes `has_history`: true when any Safari visits are stored
for that day in the requested time zone. Uploaded days with zero Shorts get a green
checkmark and count toward **Shorts-free days**. Days without history say **Not
uploaded**, use a dashed chart marker, and contribute neither to the daily average
nor to achievements. The chart and table remain available even for an all-zero range.
This works with existing uploads without a migration or re-upload. It indicates data
presence, not full-day sync completion: partial uploads can change a count later, and
days with no Safari visits at all remain unknown because the exporter defers empty days.

Three decisions worth knowing about:

- **A Short is `^https?://(www.|m.)?youtube.com/shorts/<id>`**, anchored at the start so
  a search result that merely contains a Shorts link is not counted as watching one. The
  same pattern captures the video id, so `?feature=share` on the end does not turn one
  video into two.
- **Days are cut in the browser's time zone**, which the page sends with every request.
  Visits are stored in UTC, and a UTC day ends at 8pm on the US east coast — bucketing
  in UTC would file an evening of scrolling under tomorrow, which is precisely the
  reading the graph exists to give.
- **`visits` is not quite "watched"**. It estimates navigations from Safari history and
  collapses same-video records on each local day when successive timestamps are
  within two minutes, across host and query-string variants. A gap longer than two
  minutes starts a new visit. Swiping through the feed without the address bar changing
  is one count, not ten, and history cannot prove whether a video played.

Note that `tzdata` is a backend dependency for this: the deployed image is distroless
and carries no `/usr/share/zoneinfo`, so without it every zone but UTC would fail in
production while working on every developer machine.

### Reddit tracker

The **Reddit** tab derives activity from existing `browser_visits`, including history
uploaded before this feature. No migration, Reddit API credentials, or re-upload is
needed. It follows the Shorts tab's ranges, local calendar dates, chart/table views,
and missing-history treatment, with neutral language aimed at reducing browsing
rather than eliminating it.

- Switch between **estimated page opens** and **raw site visits** on the daily graph.
  Repeat records for the same post/page in the same subreddit, within two minutes of
  the previous record on that local day, count as one estimated open. Post IDs collapse
  comment links and changing slugs; hosts and query strings do not create new opens.
- Select a subreddit from the breakdown or filter to scope the graph and raw records.
  Community names are case-insensitive. Home, search, profiles, multi-community URLs,
  and post URLs without an explicit subreddit stay under **Other Reddit pages**.
- Select a chart column or daily-table date to inspect original stored records, with
  titles, URLs, local timestamps, and pagination. Raw counts include reloads/redirects
  stored by the existing ingestion API, after its `(timestamp, URL)` deduplication.
- The recent trend compares two equally long periods of completed calendar days in
  the selected range, excluding today. It appears only with history on every compared
  day and a nonzero baseline. A day with any Safari history is not a guarantee that
  the whole day has synced. Missing days do not count as zero-use achievements.

Authenticated endpoints are `GET /api/reddit/daily` and `GET /api/reddit/visits`.
Both accept `days` (1–365, default 30), `tz` (IANA zone), and optional `subreddit`;
`__none__` selects unattributed pages. The daily response contains `days` and an
all-community `subreddits` breakdown. Raw visits additionally accept a local `day`
within the window, `limit` (1–200, default 50), and `offset` (0–1,000,000), and return
`visits`, `total`, `limit`, and `offset`. Only HTTP(S) URLs on `reddit.com` or its
subdomains count; `redd.it` redirects count only if Safari also recorded a Reddit URL.

History measures page visits, not reliable minutes spent, votes, comments authored,
or activity inside the Reddit app. Private Browsing is never recorded.

### Safari history export (`cli/`)

A macOS command line tool that exports Safari's browsing history to one CSV per day in
`~/Safari-History-Exports/`, then posts it to the endpoint above as a service account.
Run it manually to catch up through yesterday. Private Browsing is never exported —
Safari does not record it.

```sh
just cli-install         # install into its own virtualenv; see access guidance below
just cli-run             # export and upload through yesterday
just cli-upload          # retry pending uploads without reading Safari
just cli-status          # configuration, permissions, pending work
```

Reading `~/Library/Safari/History.db` requires Full Disk Access. macOS may attribute
access to Rex Server or the terminal app launching the command; when that app’s grant
authorizes access, Python generally needs no separate grant. Verify with
`just cli-status` from the launcher you use. See [cli/README.md](cli/README.md) for
configuration, access guidance, and troubleshooting.

## Deployment

The app runs on AWS and is reachable **only over Tailscale**, at
`https://agents.<your-tailnet>.ts.net` (the exact URL is the `app_url` Terraform output).
There is no load balancer, no public DNS record, and no port open to the internet — the
EC2 security group allows one inbound rule, Tailscale's own WireGuard port. Off the
tailnet the instance simply does not answer.

On the instance, `tailscale serve` terminates TLS with a Tailscale-issued certificate for
the node's MagicDNS name and proxies to the app on `127.0.0.1:8080`. The container
publishes that port on loopback only, so `tailscale serve` is the sole way in. One
container serves both halves of the app: the frontend's static export at `/`, and the API
under `/api/...`. Same origin, so there is no CORS and no CDN to invalidate.
Infrastructure is managed with Terraform in `infrastructure/`.

### The database

The pantry lives in an Aurora PostgreSQL Serverless v2 cluster named `agents`, defined in
`infrastructure/rds.tf`. It sits in private subnets whose route table has no routes at
all — no internet gateway, no NAT — so there is no path to it from outside the VPC, and
its security group accepts port 5432 from exactly one source: the app instance's own
security group. Nothing else in the account can open a connection, and neither can a
laptop. To get a psql prompt, go through the instance with `just ssh`.

The instance's permission to read and write is two things together, and it needs both:

- **Network** — the ingress rule in `infrastructure/security_groups.tf`, which references
  the EC2 security group rather than a CIDR, so it keeps working when the instance is
  replaced and comes back on a different address.
- **Identity** — there is no database password for the app. It authenticates with an
  **RDS IAM token**: a 15-minute credential the app signs itself, at connect time, from
  the instance profile's credentials. The IAM policy in `infrastructure/rds.tf` allows
  `rds-db:connect` for one database user on one cluster, so revoking the app's access is
  deleting that statement.

That means nothing has to be rotated and there is no credential at rest anywhere — not
in Parameter Store, not in the image, not in Terraform state. `/agents/database-url` is a
plain `String` parameter holding a DSN with no password in it; it is no more sensitive
than a hostname.

The master user still exists for administration, but the app never uses it and neither
do you, day to day. Its password is created and **rotated by AWS** in Secrets Manager
(`manage_master_user_password`), so it never passes through Terraform — it is absent from
the plan and from state — and the instance role has no permission to read it.

Two consequences worth knowing:

- The instance's IMDS hop limit is **2**, not the usual 1, because the app runs in a
  container and Docker's bridge adds a hop. At 1 the container silently cannot read
  instance credentials and every database connection fails. The trade-off is that any
  container on that host could reach IMDS, which is fine on a box running one workload.
- A role granted `rds_iam` cannot log in with a password at all. That is the property
  being bought, and it is why the app's role is separate from the master.

Connect to it yourself over an SSM port forward through the instance — no inbound port,
no key, same trust path as `just ssh`:

```sh
just db-tunnel      # 127.0.0.1:15432 -> Aurora, until you Ctrl-C
```

The cluster scales to **zero** ACUs after an hour idle, which is what makes it affordable
for a household-sized app. The cost is that the first connection after a quiet stretch
waits roughly fifteen seconds for the cluster to resume. The connection pool starts
empty and releases idle connections so the cluster can pause again. Set
`db_min_capacity = 0.5` to keep it warm instead. Backups are retained for 7 days, storage is encrypted, and deletion protection is
on, so a `terraform destroy` fails rather than quietly taking the pantry with it.

`/health` reports process liveness only and never accesses the database. Boot checks,
`just restart`, and monitoring can poll it without resuming Aurora or preventing its
auto-pause. A healthy response does not imply database availability; API operations
that need the database handle its resume latency and connection failures.

When a write can't acquire a database connection, the production API queues the
validated write on the EC2 instance and responds with HTTP `202 Accepted`. Follow
the authenticated URL in the `Location` header to see whether the operation is
`pending`, `succeeded`, or `failed`. A finished operation includes the original
HTTP status and result. Reads may return HTTP `503` while Aurora resumes. Pantry mutations always use the queue in production to
preserve their order. For Pantry writes, send an `Idempotency-Key` UUID and reuse
it if the outcome is unknown. The same key and payload identify the same
operation. The browser supplies a key automatically.

The local SQLite queue survives service restarts and retains finished status for
seven days. The queue lives at `/var/lib/agents-operations` on the EC2 root volume.
Before replacing the instance, pause writes and let pending operations finish. A replacement drops
any work still queued on the old instance. Enabling the queue changes the systemd
unit in EC2 user data, so the first deployment requires the instance replacement
procedure below and its associated downtime.

### Tailnet prerequisites

Before the first apply, in the [Tailscale admin console](https://login.tailscale.com/admin):

1. **Enable HTTPS certificates** (DNS → HTTPS Certificates). Without this `tailscale
   serve --https=443` fails and the instance comes up with nothing listening.
2. **Generate a reusable, ephemeral, pre-approved auth key** (Settings → Keys) and set it
   as `tailscale_auth_key` in `terraform.tfvars`. All three matter: *reusable* because
   every boot registers afresh, *pre-approved* so the node needs no manual click to become
   reachable, and *ephemeral* because only an ephemeral node can delete itself on shutdown
   and hand the `agents` machine name to its replacement. The instance keeps no durable
   tailnet identity, so an expired key breaks the next **boot**, not just the next
   replacement — auth keys last 90 days at most, so rotate before then.
3. Note the tailnet's DNS name (DNS page, e.g. `tail1a2b3c.ts.net`) and set it as
   `tailscale_tailnet`. Together with `tailscale_hostname` it composes the app's only
   origin — the `app_url` output, and the `APP_BASE_URL` the instance runs with.

Sign-in redirects back to that origin, so add
`https://agents.<your-tailnet>.ts.net/api/auth/callback` to the OAuth client's authorized
redirect URIs alongside `http://localhost:3000/api/auth/callback`.

### Releasing a new version

Releasing builds the Docker image and pushes it to ECR — it does **not** deploy anything.

```sh
gh release create 0.2.0 --title "0.2.0" --notes "..."
```

This pushes the `0.2.0` tag, triggering the GitHub Actions release workflow. The image is
built from the repository root (`-f backend/Dockerfile .`) so a Node stage can run
`next build` and copy `frontend/out` into the image at `/app/static`. The frontend and the
API therefore ship as one versioned artifact and cannot drift apart.

Wait for the workflow to go green before deploying.

At startup, the service passes the deployed `app_version` parameter into the container
as `APP_VERSION`. Authenticated `GET /api/version` returns its tag portion (for example,
`{"version":"0.7.0"}`), displayed in the app footer after sign-in. The label is runtime
configuration, so a release candidate and final release can share the same image digest.
Local runs default to `dev`; set the `APP_VERSION` environment variable to override it.

### Deploying a new version

An app-version-only change updates the running EC2 instance in place. The image tag and runtime config values live
in SSM Parameter Store; the systemd unit reads them on start, so a release is an in-place
parameter update followed by a restart of `agents.service`. The app is down only for the
few seconds the container takes to come back, and the pantry is untouched — it lives in
Aurora, outside the instance entirely, so it now survives instance *replacement* too, not
just a restart.

**Step 1 — get the new image digest**

```sh
crane digest 749549498353.dkr.ecr.us-east-1.amazonaws.com/agents:0.2.0
```

**Step 2 — update `infrastructure/terraform.tfvars`**

```hcl
app_version = "0.2.0@sha256:<digest from step 1>"
```

**Step 3 — apply and roll out**

```sh
just deploy
```

That runs a full `terraform apply` and then `just restart`. An app-version-only plan
should update `aws_ssm_parameter.app_version` in place. Review the complete plan:
merged AMI upgrades and changes to `user_data` or instance settings can also replace
`aws_instance.app`. Apply intended replacements as part of the full deployment and
allow for the downtime and Tailscale requirements described below. Investigate and fix
unexpected replacements before applying. **Do not use `-target` to deploy only the SSM
parameter or avoid a replacement**, and do not suppress AMI changes with
`ignore_changes`. `just restart` then restarts the unit over SSM (no SSH, no open port) and
polls `app_url/health` from your machine until it answers, so a green run has exercised
the whole path a user takes: tailnet, `tailscale serve`, then the app.

The frontend ships inside that image, so there is no separate frontend deploy.

The Amazon Linux 2023 ARM64 AMI is pinned by ID in `infrastructure/ec2.tf`.
The lookup validates that exact image
against Amazon ownership, architecture and availability; it does not select the newest
image on every plan. Renovate's
[`aws-machine-image` datasource](https://docs.renovatebot.com/modules/datasource/aws-machine-image/)
updates the ID and image-name comment together, limited to the standard ARM64 image
with kernel 6.18. AMI PRs require review and are not automerged. Merging one intentionally
schedules an instance replacement on the next full apply.

AMI discovery requires AWS credentials in the **Renovate runner**, with
`ec2:DescribeImages` on `*`. Configure those through the runner's AWS credential chain
or an administrator-managed `aws-machine-image` host rule; do not commit credentials
to this repository. The hosted GitHub app does not inherit the deployment workflow's
AWS role. Until its runner has credentials, the pin remains stable but automatic AMI
lookups cannot succeed. The ID and the `amiFilter` region are for `us-east-1`; when
changing `aws_region`, select the corresponding image ID and update that annotation
together. A missing or deregistered pinned image should be fixed with a reviewed pin
update rather than a floating lookup or a targeted apply.

Changing config works exactly the same way. `allowed_emails`, `allowed_service_accounts`,
`google_client_id` and the derived `app_base_url` are all parameters now, so editing one
in `terraform.tfvars` and running `just deploy` takes effect on the restart.

### Error monitoring

Add your Sentry project's DSN to the `sentry_dsn` or `dsn` field on the
`agents.ryandens.com` 1Password item, then run `just env-sync`. It writes
`sentry_dsn` into `infrastructure/terraform.tfvars`, preserving the existing value
if the field is unavailable. You can also set it in that file by hand. Terraform stores it in Parameter Store, and
the service reads it at startup. The first deployment of the integration changes
EC2 user data and replaces the instance. Follow the replacement guidance above
before running `just deploy`. DSN changes after that take effect at the next
service restart. Set `sentry_dsn = ""` to disable reporting.

For local testing, export `SENTRY_DSN` before starting the backend. Both SDKs
set Sentry's native `environment` field from `SENTRY_ENVIRONMENT`. It defaults to
`development` locally, and the EC2 service sets it to `production`. Processes with
`CI=true` or `CI=1` report to `ci`, and the Dagger smoke service explicitly uses
`ci`. Sentry
creates each environment when it receives its first event, and you can select
it in the Issues environment filter. Tagged release images set both SDKs'
`release` to `agents@<full-git-sha>`. This ID stays with the image across
promotions and rollbacks. The app's visible version still comes from
`/api/version`. Backend events contain exception types, redacted messages, stack
traces with five lines of source context, route transactions, HTTP methods, and
static exception-log messages. The SDK removes request URLs, headers and bodies,
user data, log arguments, extras, local variables, and breadcrumbs. Both SDKs
redact URLs, email addresses, Bearer credentials, and common credential assignments
in exception messages and limit messages to 2,000 characters. Redaction cannot
recognize arbitrary user text: do not embed chat, browsing history, or upstream
response bodies in exceptions.

Anthropic SDK exceptions are normalized separately because their messages can
contain upstream response bodies. Sentry retains the exception class and stack,
HTTP status, recognized error category, and a validated provider request ID when
available, including for wrapped exceptions. It omits the upstream message and
response body. Redaction scans at most the first 2,000 characters of other
messages, handles quoted secrets cut by that limit, and marks truncated messages.

For a synthetic delivery check, run `python -m monitoring_smoke_test` from
`backend/` with the app's Python environment and `SENTRY_DSN` configured (or run
that module in the app container). It forces `ci` before initializing the SDK and
uses a separate smoke-test fingerprint. Tagged `deployment_smoke_test` and
`monitoring_smoke_test` exceptions are also forced into `ci`, even if a caller
inherits production configuration. Check the event ID in Sentry to confirm actual
delivery. Existing events keep their original environment and stripped contents;
the new diagnostics apply to events captured after deploying this change.

The Next.js static export picks up the same public HTTPS DSN at runtime after
sign-in. The browser reports uncaught JavaScript errors, unhandled promise
rejections, and errors that reach the app-wide React boundary. Browser events
contain release information, exception types, redacted messages, function names,
handled/unhandled mechanisms, and stack locations and Debug IDs
for the app's bundled JavaScript. The browser receives no Sentry auth token or
private key.

To enable source map uploads, set the GitHub Actions variables `SENTRY_ORG` and
`SENTRY_PROJECT` (the organization and project slugs for the configured DSN)
and the repository secret `SENTRY_AUTH_TOKEN` (a Sentry CI token with
`org:ci` scope). The tagged release workflow uses the pinned
`getsentry/action-release` action to create the Sentry release, inject Debug IDs,
and upload source maps. It packages that modified frontend export into both image
architectures and uses the action to finalize the release after publishing the image.
Production deployments continue through `just deploy`. Source maps contain
frontend source and are sent to Sentry during upload. The application image
contains only the browser assets and their embedded Debug IDs.

### Migrations

The schema belongs to Alembic (`backend/migrations/`), not to the app. `agents-migrate.service`
applies it — a `oneshot` unit that `agents.service` `Requires=` and orders itself after,
so:

- Every start of the app runs pending migrations first, from **the same image**. Code and
  schema cannot end up a version apart, because they ship as one artifact.
- A failed migration stops the app from starting rather than letting it serve against a
  schema it does not match. It surfaces as a failed unit in `journalctl -u
  agents-migrate.service`, and `just deploy` fails on the health check that follows.
- Migrations run as `agents_migrator`, which owns the schema. The app connects as
  `agents_app`, which has `SELECT/INSERT/UPDATE/DELETE` and no `CREATE` at all — so a bug
  or an injection in the running app cannot reach the schema. Both authenticate with IAM
  tokens; neither has a password.

Writing one:

```sh
just db-revision "add recipes table"   # empty revision — there is no autogenerate
just db-migrate-sql                    # review the SQL it would run
just db-migrate                        # apply locally
```

There is deliberately no autogenerate: the app has no SQLAlchemy models (it is raw
psycopg and pydantic), so there is nothing to diff a schema against. Migrations are
hand-written SQL, one transaction per revision, under a Postgres advisory lock with a
short `lock_timeout` so a migration queued behind a long query fails fast instead of
blocking every later query on the table.

### One-time: create the app's database role

After the **first** apply, the two IAM-authenticated roles have to be created once. The
app cannot do it itself — it holds no password, and a role that could grant `rds_iam` is
exactly what it must not have:

```sh
just db-bootstrap
```

That reads the AWS-managed master password from Secrets Manager **on your machine**,
opens an SSM port forward through the instance, and runs the `CREATE ROLE` /
`GRANT rds_iam` SQL for both roles — granting the schema to `agents_migrator` and DML
only to `agents_app`, with `ALTER DEFAULT PRIVILEGES` so tables a future migration
creates stay readable and writable by the app. The master password is never given to the
instance, so this is the one operation that uses your own AWS credentials rather than the
instance's. It is idempotent, and only needs re-running if `db_app_username` or
`db_migrator_username` changes.

Until it has run, the app starts and fails its health check with an authentication
error — which is the boot gate doing its job.

**What still replaces the instance:** rotating `google_client_secret` or the session
secret, and changing the AMI, instance type or the Tailscale settings — plus anything
else that edits the systemd unit, which is why the move to Aurora replaced it once. That
is now a downtime event and nothing more: the pantry lives in the database, so an
instance can be rebuilt without losing anything. Secret rotation is
deliberate — a hash of each secret is embedded in `user_data` so the instance is rebuilt
rather than relying on someone remembering to restart it. Those are the cases the
paragraph below applies to.

When the instance *is* replaced: a machine name in Tailscale stays reserved by whatever still holds it, so the shutdown has to *delete* the retired node, not just disconnect it — otherwise the replacement joins as `agents-1` while `app_url` and the OAuth redirect URI still point at `agents`, and the deploy silently lands nowhere. That is what the ephemeral auth key buys: `tailscale logout` in the unit's `ExecStop` removes the node outright, and only works because the node is ephemeral. It depends on a graceful shutdown, so it does **not** cover an instance that is killed rather than stopped — Tailscale reaps an idle ephemeral node on its own, but [only after 30–60 minutes](https://tailscale.com/kb/1111/ephemeral-nodes). Replace inside that window and the name is still taken.

Auth-related variables live alongside `app_version` in `terraform.tfvars` — see
`terraform.tfvars.example`. `google_client_secret` and a generated session key are stored
as SSM `SecureString` parameters, and the non-secret config as plain `String` parameters;
all of them are fetched by the systemd unit at start rather than rendered into EC2 user
data, where anything on the box could read them and where every edit would cost a new
instance. There is no `app_base_url` variable: the app has exactly one origin now, so it
is derived from `tailscale_hostname` and `tailscale_tailnet` and surfaced as the `app_url`
output.

If a restart fails, the unit fails loudly rather than starting with half a configuration —
a required parameter that cannot be fetched aborts the start, leaving the previous
container's environment file untouched. `just ssh` then `journalctl -u agents.service` has
the detail.

If the app ever comes up as `agents-1.<tailnet>.ts.net`, a retired node is still holding
the name. Delete it from the admin console's machine list, then replace the instance again
(`terraform -chdir=infrastructure apply -replace=aws_instance.app`) — renaming the new node
in the console is not enough, because the `-1` suffix sticks even after the conflict is
gone.

To get a shell on the running instance:

```sh
just ssh
```

It reads `ec2_instance_id` from the terraform state and hands it to `aws ssm
start-session`, so it needs no SSH key and no inbound port — the instance has neither.
Runs from anywhere in the repo. Extra arguments are passed through to `aws ssm
start-session`, e.g. `just ssh --profile prod`.

## Development

Pull requests run [Promptfoo Code Scan](https://www.promptfoo.dev/docs/code-scanning/github-action/)
for LLM security risks. The installed Promptfoo Scanner GitHub App authenticates
through OIDC, so no API key secret is required. Medium and higher findings appear
in PR reviews and GitHub code scanning. Fork PRs require a maintainer to request a
scan by commenting `@promptfoo-scanner`; automatic fork scanning is disabled.
The workflow lives in `.github/workflows/promptfoo-code-scan.yml`, with action
versions pinned to commits and maintained by Renovate.

```sh
just dev            # start both servers with hot-reload
just serve          # build the frontend and serve everything from :8000, like production
just docker-run     # build and run the production image on :8080
dagger check -j 2 --progress report # all checks, including scanners, lint and formatting
dagger generate -y                # apply Ruff fixes/formatting and SDK updates
dagger check --generated=false --check backend-test

just db-up          # local Postgres on :5432
just db-reset       # wipe it and start clean
just db-psql        # psql shell on it

just db-tunnel      # forward a local port to Aurora through the instance (SSM)
just db-bootstrap   # one-time: create the IAM-authenticated role in Aurora

dagger check --generated=false --check frontend-test --check frontend-lint --check frontend-typecheck
just frontend-build # materialize the static export for host serving
dagger check --generated=false --check cli-test
```

### How the tests use Postgres

Dagger provisions disposable Postgres 17 services for backend tests and image smoke
tests. No host database or Docker socket is passed into the test containers. Start
Docker before running Dagger. The store is almost entirely SQL, so tests use the
same PostgreSQL major version as Aurora.

When running pytest directly on the host, `backend/conftest.py` starts Postgres
through [testcontainers](https://testcontainers.com/). Set `TEST_DATABASE_URL` to use
an existing test database; fixtures truncate it, so use a disposable database.

`dagger check --generated=false --check smoke` builds the production image, runs
`alembic upgrade head`, and checks the frontend/API/CLI seams against a separate
Postgres service. This is the same smoke check CI runs.

`scripts/smoke_test.py` checks a running container end to end: that `/health` reports
process liveness, `/` serves the React app, `/api/*` still reaches FastAPI
rather than the static mount, and `/pantry` redirects to `/pantry/`. It is stdlib-only, so
CI runs it without installing anything. Point it at any deployment:

```sh
python3 scripts/smoke_test.py "$(terraform -chdir=infrastructure output -raw app_url)"
```
