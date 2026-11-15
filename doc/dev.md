# tCF Developer Guide

## Prerequisites

Install:

- [Git](https://git-scm.com/book/en/Getting-Started-Installing-Git)
- [Docker Desktop](https://docs.docker.com/get-docker/) with Docker Compose v2
- [VS Code](https://code.visualstudio.com/) with the [Dev Containers extension](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-containers)
- [uv](https://docs.astral.sh/uv/) for host-side Python checks
- Node.js and npm for JavaScript checks

You also need access to the tCF Google Drive if you need a database dump.

## Initial setup

Clone the repository and create the local environment file:

```bash
git clone https://github.com/thecourseforum/theCourseForum2.git
cd theCourseForum2
cp .env.example .env
```

PostgreSQL reads the values in `.env` when its data directory is initialized.
`.env` is local-only and is excluded from Docker build contexts. Never put
production credentials in it.

## Compose architecture

The Compose project is named `tcf`.

Services without a profile provide the shared local infrastructure:

| Service | Purpose | Local address |
| --- | --- | --- |
| `db` | PostgreSQL 18.1 | internal only |
| `valkey` | Cache, sessions, and Cachalot | internal only |
| `minio` | RustFS, S3-compatible media storage | API `localhost:9000`, console `localhost:9001/rustfs/console/` |
| `minio-init` | Creates the RustFS media bucket, then exits | none |
| `cdn` | Serves the collected static files through Caddy, like CloudFront in production | `http://localhost:8081` |

The `full` profile adds the production-shaped application services:

| Service | Purpose |
| --- | --- |
| `release` | Migrations, Cachalot invalidation, and session cleanup |
| `web` | Bundled Django application served by Gunicorn on `localhost:8000` |

The `dev` profile adds the VS Code development container:

| Service | Purpose |
| --- | --- |
| `devcontainer` | Development tools, Node.js, uv, and Docker-outside-of-Docker access |

The Compose profile controls which containers run; it does not select Django
settings. Local containers use `TCF_ENV=local` by default. ECS production tasks
set `TCF_ENV=prod` and use AWS RDS, ElastiCache, and S3.

## Choose a local workflow

### VS Code devcontainer (recommended for development)

Open the repository in VS Code and run **Dev Containers: Reopen in Container**.
If the container was previously created, use **Dev Containers: Rebuild and
Reopen in Container** after changing the Compose or devcontainer setup. The
devcontainer uses the `dev` profile, bind-mounts the repository at `/app`, and
installs the development dependencies.

For a first-time setup, restore the database from a host terminal before
opening or rebuilding the devcontainer:

```bash
cp .env.example .env
# Copy the private db/latest.dump backup into db/latest.dump first.
./scripts/reset-db.sh
```

The reset script is destructive: use it only for initial setup or when you
intentionally want to replace the local database. Migrations create the schema
but do not populate course data. It may stop or remove the existing
devcontainer, so run it from the host rather than a devcontainer terminal.

Inside the devcontainer terminal, start the infrastructure, apply migrations,
and run Django. `runserver` serves static files straight from
`tcf_website/static`, so edits show up without collecting them. The `release`
command is a one-off task; it does not start the `web` service, so the final
command starts Django:

```bash
docker compose up -d
docker compose --profile full run --rm release
uv run python manage.py runserver 0.0.0.0:8000
```

The devcontainer does not permanently forward port 8000. Use VS Code's Ports
panel to forward port 8000, then open <http://localhost:8000>.

The devcontainer controls sibling Compose services through the mounted Docker
socket. Do not run a full `docker compose down` from inside the devcontainer;
run destructive lifecycle commands from a host terminal instead.

### Bundled production-shaped web service

To run the complete local stack with Gunicorn:

```bash
docker compose --profile full up --build
```

The `release` task waits for PostgreSQL, Valkey, and RustFS bucket initialization,
then `web` starts only after `release` succeeds.

The plain command below starts infrastructure/CDN only and does not start
Django:

```bash
docker compose up
```

Once the full stack is running:

- Website: <http://localhost:8000>
- Static CDN: <http://localhost:8081>
- RustFS console: <http://localhost:9001/rustfs/console/>

Do not run the devcontainer server and bundled `web` service on port 8000 at
the same time.

## Database dumps

Download the latest custom-format backup manually from the database backup
folder and save it as `db/latest.dump`.

From a host terminal, reset the local database and restore the dump with:

```bash
./scripts/reset-db.sh
```

The script stops Compose services without deleting named volumes, clears the
public schema, and restores the dump through `docker compose exec`. Start the
chosen local workflow again afterward.

Create a custom-format local backup with:

```bash
./scripts/local_dump.sh [filename.dump]
```

To remove all local database and object-storage data:

```bash
docker compose --profile full down -v
```

## Run Django management commands

In the running bundled web service:

```bash
docker compose --profile full exec web python manage.py shell
docker compose --profile full exec web python manage.py fetch_clubs
docker compose --profile full exec web python manage.py load_grades ALL_DANGEROUS
```

In the devcontainer:

```bash
uv run python manage.py shell
uv run python manage.py fetch_clubs
uv run python manage.py load_grades ALL_DANGEROUS
```

For a one-off bundled-container command:

```bash
docker compose --profile full run --rm web python manage.py <command>
```

## Environment modes

`TCF_ENV` selects the Django runtime mode:

- `local`: local development settings and debug tools; uses Postgres, Valkey, and RustFS
- `ci`: debug disabled; uses the same Compose-backed services in GitHub Actions
- `prod`: production settings; uses AWS RDS, ElastiCache, and S3; ECS must set this explicitly

The Compose `full` profile does not automatically set `TCF_ENV=prod`.

## AI review summaries (Amazon Bedrock)

`generate_ai_summaries` uses Bedrock's Converse API with Amazon Nova Lite
(`us.amazon.nova-lite-v1:0`) in `us-east-1` by default. Set `BEDROCK_MODEL_ID`
and `BEDROCK_REGION` in `.env` to change these; `--model` overrides the model
for a single run. OpenRouter credentials are no longer used.

Use AWS credentials for the tCF account through the normal boto3 credential
chain: an SSO profile (`AWS_PROFILE`) locally, environment credentials (including
`AWS_SESSION_TOKEN` for temporary credentials), or an ECS task role. A container
must have access to that profile/credentials too. No new dependency is needed.

The calling identity needs `bedrock:InvokeModel` on the selected inference
profile and its foundation model in every destination region. The default US
Nova Lite profile requires resources matching the following (replace
`<account-id>` with the tCF account ID):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": "bedrock:InvokeModel",
    "Resource": [
      "arn:aws:bedrock:us-east-1:<account-id>:inference-profile/us.amazon.nova-lite-v1:0",
      "arn:aws:bedrock:us-*::foundation-model/amazon.nova-lite-v1:0"
    ]
  }]
}
```

Account policies, permissions boundaries, and SCPs must also allow these calls.
If changing models or source regions, adjust those permissions accordingly.
See AWS's [inference profile prerequisites](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html)
and [Nova Converse examples](https://docs.aws.amazon.com/nova/latest/userguide/using-converse-api.html).

Run from the devcontainer or another configured Django environment:

```bash
# Preview matching pairs without AWS credentials or API calls.
uv run python manage.py generate_ai_summaries --limit 5 --missing-only --dry-run
# Generate and save summaries (requires AWS credentials and Bedrock access).
uv run python manage.py generate_ai_summaries --limit 5 --missing-only
# Select another Bedrock model or inference profile.
uv run python manage.py generate_ai_summaries --model us.amazon.nova-pro-v1:0 --limit 5
```

Existing pair selection, review filters, and summary records are retained.
The SDK retries throttling and transient errors. Blocked, truncated, empty, or
failed responses leave an existing summary intact and count as failures in the
command's output. Generation remains an explicit management command.

## Pre-commit hooks

The development dependencies include `prek`, a compatible replacement for
pre-commit. Inside the devcontainer, install the hooks once per checkout:

```bash
uv run prek install
```

The hooks run automatically before commits. Run them manually with:

```bash
uv run prek run --all-files
```

## Local quality checks

Run the same host-side checks used by CI:

```bash
uv sync --frozen --group dev --no-install-project
uv run ruff check .
uv run ruff format --check .
uv run djlint tcf_website/templates --check --lint
uv run ty check
npm ci
npx eslint -c .config/.eslintrc.yml tcf_website/static/
```

Run the Compose-backed Django tests with:

```bash
docker compose --profile full run --rm --build web python manage.py test
```

GitHub Actions runs these tests with coverage against the same PostgreSQL,
Valkey, and RustFS services.

## Useful documentation

- [Useful commands](useful-commands.md)
- [Semester data](semester-data.md)
- [Grade data](grade-data.md)

## Authentication

Login, logout, and profile functionality requires additional Cognito
credentials. Consult the project maintainers if you need access.
