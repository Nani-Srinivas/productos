# Deploying ProductOS

ProductOS is four things that run together: a Postgres database (with pgvector), the API, a background worker, and the web app. Vercel alone cannot host all of that, because the API and the worker are long-running Python processes and the database has to be Postgres with row-level security. There are three realistic ways to publish it.

> **Tested status.** The free route (Neon, Render, Vercel) has been followed end to end. The Docker Compose route, `docker-compose.prod.yml` and the Caddyfile have not been built or run, so expect to fix small things on a first deploy there. Run the checklist at the end before real users sign up.

| Option | Effort | Good for |
|---|---|---|
| **Free: Neon + Render + Vercel** | Low | A portfolio or demo that costs nothing. Steps below. |
| **A. One server with Docker Compose and Caddy** | Low | A demo or a small team. One bill, one place to look. |
| **B. Self-hosted "Vercel" (Coolify, Dokploy)** | Low once the server exists | Push to Git and it deploys, with a dashboard, on your own server. |
| **C. Split: Vercel for the web app, another host for the API** | Medium | You want Vercel's preview deploys for the front end. |

## Free hosting: Neon (database) + Render (API) + Vercel (web app)

This costs nothing and needs no card. The API runs the background worker inside the same process (`RUN_WORKER_IN_API` defaults to true) and Redis is optional, so three free services are enough. Use `LLM_PROVIDER=mock` so there is no model bill.

**Free-tier behaviour to expect:** Render's free API sleeps after about 15 minutes without traffic, so the first request after a quiet period takes 30 to 60 seconds. The web app covers this with a "Waking up the server" screen (`frontend/src/components/api-gate.tsx`) that polls `/api/v1/health`, then `/api/v1/health/ready`, and opens the app when both answer. A free UptimeRobot monitor on `/api/v1/health` every 5 minutes keeps the API from sleeping at all. Render's free plan has 512 MB of RAM. Neon pauses an idle database and wakes it on the next query.

### 1. Make three secrets
Run these in PowerShell or any terminal with Python. Each prints one random value. Keep them, and never commit them.

```bash
python -c "import secrets; print(secrets.token_urlsafe(24))"                          # APP_DB_PASSWORD
python -c "import secrets; print(secrets.token_urlsafe(48))"                          # JWT_SECRET
python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"   # SECRETS_KEY
```
Do not change `JWT_SECRET` or `SECRETS_KEY` once people have signed up: a new `JWT_SECRET` logs everyone out, and a new `SECRETS_KEY` makes saved integration credentials unreadable.

### 2. Create the database on Neon
Sign up at neon.tech and create a project. In **Connection details**, turn **Connection pooling off** and copy the host, user, password and database name. The string looks like `postgresql://neondb_owner:<password>@ep-xxxx-pooler.<region>.aws.neon.tech/neondb?sslmode=require`. **Remove `-pooler` from the host.** The app needs the direct connection.

### 3. Create the tables (run once, from your computer)
Render's free plan has no pre-deploy command, so run the migration yourself. From the `backend` folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # if scripts are blocked: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
pip install -e .

$h  = "ep-xxxx.<region>.aws.neon.tech"   # the Neon host without -pooler
$db = "neondb"
$env:APP_DB_PASSWORD        = "<APP_DB_PASSWORD>"
$env:MIGRATION_DATABASE_URL = "postgresql+psycopg2://neondb_owner:<neon-owner-password>@${h}/${db}?sslmode=require"
$env:DATABASE_URL           = "postgresql+asyncpg://productos_app:$($env:APP_DB_PASSWORD)@${h}/${db}?ssl=require"
$env:USE_PGVECTOR           = "false"

alembic upgrade head
alembic current          # must print: 0001_initial (head)
```
`alembic upgrade head` prints nothing when it succeeds. The migration creates a restricted database user, `productos_app`, with the password you set. Print the finished app connection string with `$env:DATABASE_URL`, because you need it in the next step. On macOS or Linux use `export` and `source .venv/bin/activate`.

To look inside the database from your computer, use `psql "postgresql://neondb_owner:<password>@<host>/<db>?sslmode=require" -c "\dt"`, which should list about 38 tables, or connect with DBeaver or pgAdmin using the same string.

### 4. Deploy the API on Render
**New → Web Service**, connect the GitHub repository, then:

| Setting | Value |
|---|---|
| Language | Docker |
| Root Directory | `backend` |
| Dockerfile Path | `./Dockerfile` |
| Docker Build Context Directory | `.` |
| Instance type | Free |
| Health Check Path (under Advanced) | `/api/v1/health` |

Environment variables (use **Add from .env** and paste, with no quotes):

```
ENVIRONMENT=production
DATABASE_URL=postgresql+asyncpg://productos_app:<APP_DB_PASSWORD>@<host without -pooler>/<db>?ssl=require
APP_DB_PASSWORD=<APP_DB_PASSWORD>
JWT_SECRET=<JWT_SECRET>
SECRETS_KEY=<SECRETS_KEY>
LLM_PROVIDER=mock
USE_PGVECTOR=false
CHECKPOINTER=memory
ENABLE_FAULT_INJECTION=false
PORT=8000
CORS_ORIGINS=http://localhost:3000
```
Deploy. When it is live, `https://<name>.onrender.com/api/v1/health` returns an ok message and `/docs` shows the API docs. The root address `/` shows `{"detail":"Not Found"}`, which is normal.

### 5. Deploy the web app on Vercel
**Add New → Project**, import the repository, set **Root Directory** to `frontend`, and add the environment variable `NEXT_PUBLIC_API_URL=https://<name>.onrender.com/api/v1`. Deploy.

### 6. Let the API accept the web app
In Render, change `CORS_ORIGINS` to the Vercel address, for example `https://productos-xxxx.vercel.app` (no slash at the end), then **Save, rebuild and deploy**.

### 7. Use it
Open the Vercel address and **sign up again**: the deployed app has its own empty database, so local accounts and data do not exist there. Then choose **Load fictional demo data** on Overview and open **New chat**. If you add a custom domain or a Vercel preview URL, add it to `CORS_ORIGINS` too (comma separated).

### When something goes wrong

| Symptom | Cause and fix |
|---|---|
| Render logs: `relation "jobs" does not exist` | The tables are not in the database Render connects to. Run step 3 against that database and check `alembic current`. |
| `alembic` is not recognized | The virtual environment is not active. Activate it and run `pip install -e .`. |
| Sign-up fails with a CORS message in the browser console | `CORS_ORIGINS` in Render does not match the Vercel address exactly. |
| Requests go to `localhost` or the wrong address | `NEXT_PUBLIC_API_URL` is wrong. It is baked in at build time, so change it and redeploy on Vercel. |
| `password authentication failed for user "productos_app"` | `APP_DB_PASSWORD` and the password inside `DATABASE_URL` differ. Make them the same. |
| First page load takes a minute | Render's free API was asleep. A free uptime monitor (UptimeRobot) pinging `/api/v1/health` every 5 minutes keeps it awake. |

If a database password ever appears in a chat, screenshot or commit, reset it in Neon (**Roles → Reset password**) and update the connection strings.

## A. One server with Docker Compose

You need a Linux server (2 vCPU and 4 GB RAM is enough; any VPS) with Docker, and a domain.

1. **Point the domain at the server.** Create an `A` record, for example `productos.example.com`, with the server's IP. Open ports 80 and 443 in the firewall.
2. **Get the code on the server.**
   ```bash
   git clone https://github.com/<you>/productos.git && cd productos
   make env            # writes .env with fresh random secrets
   ```
3. **Edit `.env`.** Set these three, and leave the secrets that `make env` wrote:
   ```
   DOMAIN=productos.example.com
   WEB_ORIGIN=https://productos.example.com
   PUBLIC_API_URL=https://productos.example.com/api/v1
   ```
   `PUBLIC_API_URL` is compiled into the web app at build time, so change it before you build, and rebuild if you change it later.
4. **Start it.**
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
   ```
   The `migrate` service creates the tables and the restricted database role first. Caddy then requests an HTTPS certificate on its own. Open `https://productos.example.com`, sign up, and load the demo data.
5. **Update later.**
   ```bash
   git pull
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
   ```

What the production overlay changes: only ports 80 and 443 are open (Postgres, the API and the web app are no longer published), containers restart after a crash or reboot, and the browser and the API share one origin (`/api/*` goes to the API, everything else to the web app).

Useful commands:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f api worker caddy
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec db pg_dump -U productos productos > backup.sql
```

## B. Self-hosted "Vercel": Coolify or Dokploy

Both are open-source dashboards you install on your own server. You connect the GitHub repository, point them at `docker-compose.yml`, and they build and deploy on every push, issue HTTPS certificates and keep logs. If you use one of them, you do not need `docker-compose.prod.yml` or the Caddyfile, because the dashboard provides the reverse proxy. Set the same environment variables in its settings (`POSTGRES_PASSWORD`, `APP_DB_PASSWORD`, `JWT_SECRET`, `SECRETS_KEY`, `WEB_ORIGIN`, `PUBLIC_API_URL`), give the `web` service your domain on port 3000 and the `api` service the same domain on the path `/api`, and remove the `ports:` lines you do not want public.

## C. Vercel for the web app, another host for the rest

1. **Database.** Use a Postgres that offers pgvector (Neon, Supabase, Railway and others do). The first migration creates a restricted role named `productos_app`, so the user in `MIGRATION_DATABASE_URL` must be allowed to create roles. Check this with your provider before you start. If it cannot, create the role yourself and ask for the migration to be adjusted.
2. **API and worker.** Deploy `backend/` as two services from the same Dockerfile (Railway, Render and Fly.io all do this): one running the default command, one running `python -m app.workers.runner`. Set `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `APP_DB_PASSWORD`, `JWT_SECRET`, `SECRETS_KEY`, `ENVIRONMENT=production`, `CORS_ORIGINS=https://<your-vercel-domain>` and `CHECKPOINTER=postgres`. Run `alembic upgrade head` once as a release or pre-deploy command.
3. **Web app on Vercel.** Import the repository, set the **Root Directory** to `frontend`, and add the environment variable `NEXT_PUBLIC_API_URL=https://<your-api-domain>/api/v1`. Vercel runs the build itself and ignores the `Dockerfile`.
4. Every Vercel preview URL is a new origin, and the API only accepts origins listed in `CORS_ORIGINS`. Add the preview domain there if you want previews to work.

## Checklist before real users

- `.env` is not in Git, and every secret is random (`make env` does this). Rotate any secret that was ever committed.
- `ENVIRONMENT=production` and `ENABLE_FAULT_INJECTION=false`. The API refuses to start in production with a weak `JWT_SECRET`, a missing `SECRETS_KEY`, or fault injection on.
- Only ports 80 and 443 are reachable from the internet. Postgres is never public.
- Serve over HTTPS only. The login token is kept in the browser, so HTTPS and a careful content policy matter more than usual.
- Back up the `pgdata` volume (or run `pg_dump` on a schedule) and test a restore.
- `LLM_PROVIDER=mock` gives templated text. For real answers set `anthropic` or `openai` and a key, run the benchmark against that provider first, and read [LIMITATIONS](LIMITATIONS.md). The real-provider paths have not been exercised.
- Watch the cost: each investigation has a token limit (`INVESTIGATION_TOKEN_BUDGET`), but there is no monthly spending cap per organization yet.
