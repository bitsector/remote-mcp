# remote-mcp

A remote MCP server (Python, FastMCP) that gives AI clients **read-only** access to an
allowlisted set of Supabase tables in the `erp` schema, over Streamable HTTP.

Tools: `list_tables`, `describe_table`, `query_table`.

> **Not production-ready.** The server has no authentication yet. Anyone with the URL can
> read every allowed table, and the Supabase secret key bypasses Row Level Security. Turn
> public access off when you are not testing (see [Turn it off and on](#turn-it-off-and-on)).

## Configuration

All settings are environment variables. Locally they come from `.env` (see `.env.example`);
on Cloud Run they are set on the service.

| Variable | Required | Kind | Description |
|---|---|---|---|
| `SUPABASE_PROJECT_REF` | yes | config | 20-letter project ref, as in `https://<ref>.supabase.co` |
| `SUPABASE_SECRET_KEY` | yes | **secret** | `sb_secret_...` key. Cloud Run reads it from Secret Manager |
| `ALLOWED_TABLES` | yes | config | Comma-separated table names. Empty means no access |
| `LOG_LEVEL` | no | config | `DEBUG`, `INFO` (default), `WARNING`, `ERROR` |
| `LOG_TIMEZONE` | no | config | IANA zone for log timestamps, e.g. `Asia/Manila`. Default `UTC` |
| `HOST` / `PORT` | no | config | Default `127.0.0.1:8000`. The container sets `0.0.0.0:8080` |

## Run locally

Needs Python 3.14+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env      # then fill in the values
chmod 600 .env
remote-mcp                # serves http://127.0.0.1:8000/mcp
```

## Test a running server

```bash
U=http://127.0.0.1:8000/mcp     # or the Cloud Run URL + /mcp
H=(-H 'content-type: application/json' -H 'accept: application/json, text/event-stream')

curl -s $U "${H[@]}" -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | jq '.result.tools[].name'

curl -s $U "${H[@]}" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call",
  "params":{"name":"query_table","arguments":{"table":"customers","columns":["custname"],"limit":3}}}' \
  | jq '.result.structuredContent'
```

Add it to Claude Code, then start a new conversation and check `/mcp`:

```bash
claude mcp add --transport http remote-mcp "$U"
```

`/healthz` answers locally, but **not on Cloud Run**: Cloud Run reserves URL paths ending
in `z` and returns its own 404 for them. Use the `tools/list` call above instead.

## Deploy to Cloud Run

Infrastructure is managed with Terraform in [`infra/`](infra/): the Artifact Registry
repository, the Secret Manager secret, the service account and the Cloud Run service.
The container image is built and pushed with Docker; Terraform only points the service
at a tag. Manage the service through Terraform only: changes made with `gcloud run`
are overwritten by the next `terraform apply`.

### One-time setup on your machine

```bash
gcloud auth application-default login          # credentials Terraform uses
gcloud auth configure-docker us-central1-docker.pkg.dev
cp infra/terraform.tfvars.example infra/terraform.tfvars   # then fill in (git-ignored)
terraform -chdir=infra init
```

### Deploy or update

Commit first: the image tag is the commit hash.

```bash
REPO=$(terraform -chdir=infra output -raw image_repository 2>/dev/null) \
  || REPO=us-central1-docker.pkg.dev/<gcp-project>/remote-mcp/remote-mcp   # before the first apply
TAG=$(git rev-parse --short HEAD)

docker build --platform linux/amd64 -t $REPO:$TAG .     # 1. build
docker push $REPO:$TAG                                  # 2. push
terraform -chdir=infra apply -var image_tag=$TAG        # 3. new revision
```

**Step 3 is always needed.** Cloud Run does not watch the registry: each revision is pinned
to the image it was deployed with, so pushing an image changes nothing until you apply.

```bash
terraform -chdir=infra output mcp_url     # the endpoint for clients
```

### Start from nothing (new project)

Delete `infra/imports.tf` (it adopts resources that were first created by hand), then
create the registry and the secret before the service, because the service needs an image
and a secret value to start:

```bash
terraform -chdir=infra apply -var image_tag=none \
  -target=google_artifact_registry_repository.images \
  -target=google_secret_manager_secret.supabase_key

grep '^SUPABASE_SECRET_KEY=' .env | cut -d= -f2- | tr -d '"\n' | \
  gcloud secrets versions add supabase-secret-key --data-file=-

# then build, push and apply as in "Deploy or update"
```

### Change config

Edit `infra/terraform.tfvars` (`allowed_tables`, `log_timezone`, `max_instances`) and run
`terraform -chdir=infra apply -var image_tag=<current tag>`. No build needed.

### Rotate the Supabase key

The key is never stored in Terraform state: add the new value with gcloud, then roll it
out by pinning the new version number.

```bash
grep '^SUPABASE_SECRET_KEY=' .env | cut -d= -f2- | tr -d '"\n' | \
  gcloud secrets versions add supabase-secret-key --data-file=-     # prints the version

terraform -chdir=infra apply -var image_tag=<current tag> -var secret_version=<new version>
```

## Turn it off and on

The service scales to zero when idle, so it costs nothing while unused. Its URL is reachable
only by hostname, not by scanning an IP, but anyone who has the URL can wake it.

```bash
# off: calls get 403 at Google's front end; no instance starts; nothing is deleted
terraform -chdir=infra apply -var image_tag=<current tag> -var public=false

# on
terraform -chdir=infra apply -var image_tag=<current tag> -var public=true

# delete only the service (registry, images, secret and account stay)
terraform -chdir=infra destroy -var image_tag=none -target=google_cloud_run_v2_service.mcp
```

A plain `terraform destroy` removes everything it manages, **including the secret and all
images**.

## Logs

Every tool call, Supabase request and HTTP request leaves one line with an ISO 8601
timestamp and UTC offset. Argument values and query strings are not logged.

```bash
gcloud run services logs read remote-mcp --region us-central1 --project <gcp-project> --limit 50
```
