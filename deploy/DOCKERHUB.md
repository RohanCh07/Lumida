# Lumida

**Light on your data.** Point Lumida at your databases and it finds what's wrong: links nobody declared, orphan rows, sudden empties, out-of-range values, volume drops, tables that stopped updating, broken business rules. Every finding comes with the numbers behind it.

- **Self-hosted.** Everything runs on your machines. No account, no telemetry; nothing is sent to Lumida's makers.
- **Read-only** against your databases: read-only transactions, timeouts, sampling. It never writes to them.
- Postgres, MySQL, Oracle and Snowflake drivers included (SQL Server: build the variant yourself, see below).
- AI is optional and uses **your own** provider and key (any OpenAI-compatible service, including a local Ollama, or Gemini). `LUMIDA_OFFLINE=true` blocks every outside call.
- Open source, Apache-2.0: https://github.com/RohanCh07/Lumida

Images for **linux/amd64** and **linux/arm64** (Apple silicon, AWS Graviton, Raspberry Pi 4/5).

## Quick start (Lumida + its own Postgres)
```bash
mkdir lumida && cd lumida
curl -fsSLO https://raw.githubusercontent.com/RohanCh07/Lumida/main/deploy/docker-compose.yml
curl -fsSL https://raw.githubusercontent.com/RohanCh07/Lumida/main/deploy/.env.example -o .env
# edit .env: set POSTGRES_PASSWORD, and add one URL per database to watch, e.g.
#   SHOP_DB_URL=postgresql+psycopg://lumida_readonly:<password>@db-host:5432/shop
docker compose up -d
docker compose logs lumida | grep "Setup code"
```
Open **http://127.0.0.1:8000**, enter the setup code, create the first admin, then *Databases → Add a database*.

## Just the container (you already have a Postgres for Lumida)
```bash
docker run -d --name lumida \
  -e LUMIDA_DATABASE_URL=postgresql+psycopg://lumida:<password>@pg-host:5432/lumida \
  -e SHOP_DB_URL=postgresql+psycopg://lumida_readonly:<password>@db-host:5432/shop \
  -p 127.0.0.1:8000:8000 \
  rohanch07/lumida:latest
```
Lumida keeps everything it learns in that Postgres (it creates its tables on start), so the container itself holds no state.

## Tags
| Tag | |
|---|---|
| `0.6.0` | one exact release (recommended in production) |
| `0.6` | the newest patch of 0.6 |
| `latest` | the newest release |

## Other commands
The image's entrypoint is `lumida`, so any command works:
```bash
docker run --rm rohanch07/lumida version
docker compose exec lumida lumida run shop          # check a database now
docker compose exec lumida lumida findings shop     # what it found
```

## Ports and health
- `8000`: the web app and the API (`/api/v1`, docs at `/api/docs`). Publish it on localhost, or behind your own TLS reverse proxy.
- The container has a Docker health check; it reports healthy while the nightly scheduler is alive.
- Runs as a non-root user (uid 10001).

## SQL Server
Microsoft's ODBC driver is under Microsoft's licence, so that variant isn't published here. Build it from the repository, which accepts the licence (https://aka.ms/odbc18eula):
```bash
docker build -t lumida:sqlserver --build-arg MSSQL=yes --build-arg ACCEPT_MSSQL_EULA=yes .
```

## Learn more
- Install guide, upgrades, backups, reverse proxies: https://github.com/RohanCh07/Lumida/blob/main/docs/setup/install.md
- Read-only logins for each database: https://github.com/RohanCh07/Lumida/blob/main/docs/setup/databases.md
- Website: https://lumida.rohanchauhan.in
