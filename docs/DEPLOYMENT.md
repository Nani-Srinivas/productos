# Deploying ProductOS

ProductOS is four things that run together: a Postgres database (with pgvector), the API, a background worker, and the web app. Vercel alone cannot host all of that, because the API and the worker are long-running Python processes and the database has to be Postgres with row-level security. There are three realistic ways to publish it.

> **Not tested yet.** The Docker images and the files in this guide have not been built or run by the author. Expect to fix small things on the first deploy, and run the checklist at the end before real users sign up.

| Option | Effort | Good for |
|---|---|---|
| **A. One server with Docker Compose and Caddy** | Low | A demo or a small team. One bill, one place to look. |
| **B. Self-hosted "Vercel" (Coolify, Dokploy)** | Low once the server exists | Push to Git and it deploys, with a dashboard, on your own server. |
| **C. Split: Vercel for the web app, another host for the API** | Medium | You want Vercel's preview deploys for the front end. |

## A. One server with Docker Compose (recommended)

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
