# How dokploy-to-kedgr works

This is the background for the two scripts: where each piece of information comes from, how Dokploy concepts map to Kedgr, and what still needs a person. The README has the step-by-step instructions.

It is based on the Dokploy v0.31.8 source (the `Dokploy/dokploy` repository at that tag), the Kedgr v3.0.0 CLI and Kedgr's user guide (Kedgr was called Berthy before v2.0.0). The export has also run against a live Dokploy v0.30.5 server (see "How the tools were tested").

## Short version

Read the Dokploy API for the model, Docker on the box for what actually runs, and `/etc/dokploy` for the Compose files Dokploy deployed. Don't read Dokploy's Postgres. Since v0.29.12 the env columns are encrypted there, and the API returns them decrypted anyway.

`dokploy-export` does that for one project and keeps secret values out of everything except a 0600 folder. `dokploy-draft` turns the result into a `.kedgr/` draft plus a `MIGRATION.md` checklist. The draft passes `kedgr config validate`, and its checklist lists the decisions and cutover steps that stay with you.

## Data sources

### Dokploy API

Dokploy's API is tRPC with an OpenAPI handler. Every read is `GET /api/<router>.<procedure>?<input fields>` with the header `x-api-key`. Swagger is at `/swagger`. The API key acts as its user, so the user must be an owner or admin to see everything. Calls are written to Dokploy's audit log and rate-limited; the script retries HTTP 429.

| Endpoint | What it gives | Gaps and pitfalls |
|---|---|---|
| `project.all` | Every project with its `env`, its environments (`name`, `isDefault`), and per environment the services: ids, names, status. | No `appName`, no env of the services; use the per-service `one` calls. Projects from before environments existed have the services on the project; the script handles both shapes. |
| `environment.one?environmentId=` | The environment's shared `env` and its project. | |
| `application.one?applicationId=` | `appName`, `sourceType`, `dockerImage`, `env`, `buildArgs`, `buildSecrets`, `command`, `args`, swarm settings (`healthCheckSwarm`, `updateConfigSwarm`, placement, network, labels), limits, `replicas`, `domains`, `mounts` (with file content), `ports`, `redirects`, `security` (basic auth with passwords), `deployments`, the registry row, environment and project with their env. For `sourceType: docker`, `username` and `password` of the image's registry. | The registry row never has its password. Env holds `${{project.X}}`, `${{environment.X}}` and `${{vault.X}}` unresolved. |
| `compose.one?composeId=` | `appName`, `sourceType`, `composePath`, `composeFile` (raw source only), `composeType` (`docker-compose` or `stack`), `env`, `domains`, `mounts`, `backups` (destination without keys), `autoDeploy`, `isolatedDeployment`, `randomize`, `suffix`. | The repo's file, not what was deployed (see "Files"). |
| `postgres.one`, `mysql.one`, `mariadb.one`, `mongo.one`, `redis.one`, `libsql.one` | Image, user, database name, password, `externalPort`, mounts, backups. | |
| `schedule.list?id=&scheduleType=application\|compose` | Cron, `timezone`, `shellType`, `command`, `serviceName`, `enabled`, recent runs. | Commands come back as typed, literal API keys included. |
| `volumeBackups.list?id=&volumeBackupType=...` | Volume, cron, prefix, `keepLatestCount`, `turnOff`, destination id. | |
| `destination.all` | S3 destinations with `accessKey` and `secretAccessKey` in clear. | |
| `registry.all` | Registries without passwords. | The password can't be read back at all. |
| `settings.getDokployVersion` | The version string. | |
| `settings.getWebServerSettings` | `enableDockerCleanup`, server IP, Dokploy's host. SSH private key stripped. | |

Avoid these:

- `compose.loadServices` defaults to `type: "fetch"`, which clones the repository on the server, and `compose.fetchSourceType` is a mutation.
- Dokploy's project export/import leaves out schedules, backups, destinations and registries, and is passphrase-encrypted; it is meant for moving between Dokploy instances.
- `compose.getConvertedCompose` converts the stored source with current settings; the file on disk shows what is deployed.

### Docker on the box

An application is a Swarm service named after its `appName`. Its image is `dockerImage` for a docker source, otherwise `<appName>:latest` built on the box. Dokploy's `command` becomes `ContainerSpec.Command`, which replaces the image's entrypoint in Swarm terms; `args` become `Args`. A database is a Swarm service with its data in `<appName>-data`. A Compose app is a Compose project named `appName`, or a Swarm stack when `composeType` is `stack`.

Docker gives what the API can't:

- env as it runs, with references resolved;
- image digest, health check, published ports, mounts, networks and aliases, update order, resources;
- the Compose labels `config_files`, `working_dir` and `environment_file`, which point at the deployed file and its `.env`;
- real Compose volume names and sizes;
- the cloudflared connector, its token (account and tunnel id) and network mode;
- the `TZ` of the `dokploy` service, which decides when volume and database backups run.

Commands used, none of which change anything: `docker info`, `service ls/inspect`, `ps -a`, `inspect`, `network ls/inspect`, `volume ls/inspect`, `image inspect`, `compose config --format json --no-interpolate`, `compose config --hash '*'`, `du -sk`.

### Files under /etc/dokploy

- `/etc/dokploy/compose/<appName>/code/<composePath>`: Dokploy clones or writes the source here. At each deploy it overwrites the Compose file with its converted YAML, which adds Traefik labels for domains, `dokploy.*` labels, the isolated-deployment network and randomize suffixes, and drops all comments. This file, not the repo's, is what runs.
- `.env` next to it: `APP_NAME`, `COMPOSE_PROJECT_NAME`, `DOCKER_CONFIG`, `COMPOSE_PREFIX` and the app's env with references resolved, as `KEY="value"` with `\\`, `\"`, `\$` escaped. Dokploy runs `docker compose -p <appName> --env-file <dir>/.env -f <file> up -d --build --remove-orphans`.
- `/etc/dokploy/applications/<appName>/files/<filePath>`: file mounts (the API returns the same content).
- `/etc/dokploy/logs/`: deployment logs, not read.

### Dokploy's Postgres

Not used. Since v0.29.12 the env columns (application env, build args and secrets, Compose env, database env, project and environment env) are AES-256-GCM ciphertext with an `enc:v1:` prefix. The key is derived from `ENCRYPTION_KEY` or `BETTER_AUTH_SECRET`, with fallbacks. Registry passwords, S3 keys, database passwords and basic auth passwords are still plaintext. Reading the DB means decrypting with Dokploy's secret and following schema changes, for nothing the API lacks except registry passwords. A new registry token is the better answer there.

### Cloudflare API (optional)

`GET /accounts/{account}/cfd_tunnel/{tunnel}` and `.../configurations` return the tunnel name and ingress rules (`hostname`, `service`, `path`). The ids come from the connector's token, which is base64 JSON `{"a","t","s"}`. This needs a token with "Cloudflare Tunnel: Read". The script maps each hostname to the Dokploy service it reaches, by host port or Docker name.

## What the API can't give, and where it comes from

| Missing from the API | Source |
|---|---|
| `appName` in the project listing | per-service `one` call |
| Env with references resolved | running service or container env; `.env` for Compose |
| The Compose file as deployed | `/etc/dokploy/compose/...`, located through container labels |
| Whether that file still matches the containers | `compose config --hash` vs the `config-hash` label. A different Compose version in the Dokploy container also changes it, so it is only a hint |
| Image digest | `image inspect` |
| Compose volume names, sizes | `volume inspect`, `du` |
| Registry passwords of Dokploy registries | nowhere; make a new token |
| Time zone of backups | `TZ` of the `dokploy` service (UTC without it) |
| Tunnel routes | Cloudflare API |
| Owner of a host port | service and container inspect |
| `${{vault.X}}` values | only Dokploy resolves them; the running env has the value |

## Pitfalls found in Dokploy's source

- Volume and database backups are scheduled with node-schedule without a time zone, so they run in the Dokploy process's zone: UTC unless the `dokploy` service sets `TZ`. Application and Compose schedules use their own `timezone`, UTC when empty.
- Docker cleanup is on by default and runs daily at 23:50. It runs `container prune`, `image prune --all`, `builder prune` and `system prune --all`. Volumes are spared. On a box shared with Kedgr it deletes Kedgr's rollback images.
- Stopping a Compose app runs `docker compose -p <appName> stop`. Deleting it runs `compose down`, with `--volumes` when "delete volumes" is ticked, then removes its folder. If Kedgr reuses the project name, Dokploy acts on Kedgr's containers and data.
- Autodeploy on push redeploys a Compose app with `--remove-orphans`.
- Schedules run via `docker exec <container> <shell> -c <command>`, so `localhost` means the app's own container.
- A volume backup tars the volume from an ubuntu helper and uploads it with rclone to `<prefix>/<appName>/<volume>-<time>.tar`. `turnOff` stops the service first.
- `.env` uses Compose quoting, not the npm dotenv format of the env text in the API.
- `docker compose config --no-interpolate` prints `environment` and `labels` as `KEY=value` lists (checked with Compose 5.5.1).

## Recommended approach

1. Run `dokploy-export` on each Dokploy server, once per project, with `--include-secrets` and `CLOUDFLARE_API_TOKEN`. It is read-only and takes seconds.
2. Run `dokploy-draft` on a laptop and work through `MIGRATION.md`: blockers (git builds, bind/file mounts, stacks), then decisions (time zone, deploy order, cleanup jobs, secret names), then cutover steps.
3. Validate, import secrets, set the registry password and the Cloudflare token.
4. Cut over one project at a time:
   - turn off Dokploy's autodeploy, schedules and backups for it;
   - deploy with Kedgr, using `--allow-recreate` for running stateful Compose apps and `--replace-existing` for hostnames;
   - check the result;
   - remove the app from Dokploy without deleting volumes. For a Compose app whose project name Kedgr now uses, don't delete it in Dokploy at all (see the pitfalls above).

Why: the API is the only complete source of the model (schedules, backups, destinations) and decrypts env. Docker is the truth for what runs, and a migration should copy what runs; the two together catch drift. Keeping the generator separate keeps the export strictly read-only on the server and lets the draft be re-run freely.

## Mapping Dokploy to Kedgr

| Dokploy | Kedgr | Notes |
|---|---|---|
| Organization, users, SSH keys, certificates, notifications | nothing | Kedgr alerts are set up separately. |
| Server (local or remote) | `servers.<name>` of one cluster; `placement.server` on each app | Run the export on each server and draft from all the exports. One server only: no `servers` block. |
| Project | `project` | Lowercase letters, digits, `_`, `-`. |
| Environment | `-e <env>`, overlay files | |
| Shared variables, `${{project.X}}` | values repeated per app, or secrets | No shared variables; the draft writes the resolved value with a comment. |
| Application, docker source | image app, one role (`web`, or `worker` without a port) | Image without tag. Env names may keep `-` and `.`; a Compose app's may not. |
| Application built from git | image app built and pushed by CI | Blocker; build args move to CI. |
| `appName` as network name | role alias `<app>-<role>` | Draft rewrites env, job commands, secret values. |
| Compose app | Compose app, `project_name` = Dokploy `appName` | Volume data carries over. |
| Compose stack | no equivalent | Blocker. |
| Postgres/MySQL/MariaDB/Mongo/Redis/libSQL | Compose app, old volume external, `stateful: true` | Stop the old service first. |
| Env | `env.plain` / `secret` / `template` | Connection strings with a password become a template with one secret. |
| Domains, tunnel hostnames | `roles.<role>.hostnames` + `ingress.cloudflare` | Image roles only; no paths, middlewares, forward auth. |
| Redirects, basic auth | Cloudflare rules or Access, or the app | |
| Published ports | none for image apps; 127.0.0.1 for Compose | All-interface Compose ports are refused. |
| Volume mount | `roles.<role>.volumes`, renamed `<project>-<env>_<name>` | Data does not carry over; rw volume means stop-first by default. |
| Bind mount | none for image roles; admin token for Compose host paths | |
| File mount | bake into image, or env | |
| Health, replicas, CPU/memory limits, command, args | `health`, `replicas`, `resources`, `entrypoint`, `command` | No reservations, placement, restart/rollback policy, ulimits, labels. |
| Swarm update order | `deploy.order` | |
| Registries | `registries.<host>` + `secret set NAME` | Kedgr files the secret under the registry the manifest names. |
| Schedule | `jobs.<name>` | Image-app jobs run in a new container: localhost becomes the role alias. Compose jobs run inside the service. |
| Schedule time zone | top-level `timezone` (one for all) | |
| Volume backup | `backups.<name>.volume` | Stored under `<project>/<env>/<app>/<volume>/`. |
| Database backup | `backups.<name>.command` (pg_dump etc.) | |
| Destination | `destinations.<name>` (s3) | No rclone flags. |
| Deployments, rollbacks, previews | Kedgr release history | History starts fresh; no previews. |
| Autodeploy | CI calling `kedgr deploy` | |
| Docker cleanup | turn it off in Dokploy | |
| cloudflared by hand or as Compose | Kedgr's managed connector | Not drafted. |

## A project on several Dokploy servers

Dokploy's `application.one`, `compose.one` and the database `one` calls embed the `server` row of a service on a remote server: name, `ipAddress`, SSH `port` and `username`, `enableDockerCleanup`. The row also holds `metricsConfig` with the monitoring token, so the export copies only the plain fields into each service's `server`. Dokploy's own host has no row; its address is `serverIp` from `settings.getWebServerSettings`.

Each export reads Docker on its own host. A service that isn't running there and has a `server` becomes a gap naming that server. `dokploy-draft` takes several exports of one project and environment:

- Each service comes from the export whose host runs it: the one with Docker facts for it (a Swarm service, Compose containers or the deployed Compose file).
- Global facts (Dokploy settings, destinations) come from the export of Dokploy's own host, else the first one.
- Secret names are each export's own, so the draft maps them by value onto one set. A name another export already uses for a different value gets a suffix, in `secret_name` fields, database password names and `<<secret:NAME>>` markers.
- Warnings and gaps that name a service another export runs are dropped. Tunnel connectors are joined.

The manifest declares one cluster when the services span two or more servers. Kedgr v3.0.0 needs exactly one `agent: true`, an `address` on every server, and `placement.server` on every Compose app and every role with volumes. The draft pins every app to the server it ran on.

What that means on the servers:

- Dokploy's server setup runs `docker swarm init` on every remote server, and `kedgr setup` refuses a server that is in another Swarm. A server joins only after `docker swarm leave --force`, which stops Dokploy's Swarm services on it (every project's) and removes its `dokploy-network`. The agent goes on Dokploy's host because its Swarm can stay: Dokploy keeps running there.
- Once a server joins Dokploy's Swarm, Swarm may start Dokploy's unpinned services there at their next update.
- On a server other than the agent's, `kedgr node` accepts only volumes with Kedgr's labels, or of a Compose project Kedgr has deployed. A Dokploy Compose app keeps its project name, so its volumes qualify once Kedgr has deployed it there. A Dokploy database volume does not, so the draft flags it.
- Dokploy's Docker cleanup is a per-server setting on remote servers. The draft adds a TODO for each one where it's on.

## What can't be automated

- Building images Dokploy built from git (CI setup).
- Copying data of renamed image-app volumes. It needs a stop window.
- The cutover order and the Dokploy UI clicks: autodeploy, schedules, backups, Docker cleanup, and removing apps without "delete volumes".
- Judgement calls: time zone, `start-first` with a shared volume, dropping cleanup jobs, secret names.
- For a project on several servers: private addresses, firewall rules, one Docker build everywhere, and taking each remote server out of Dokploy's Swarm.
- The Cloudflare API token and new registry tokens.
- Traefik features: paths, middlewares, redirects, basic auth.
- `${{vault.X}}` references beyond their current value.

## How the tools were tested

Against a live server:

- One export of a project with an image application and a Compose app, on Dokploy v0.30.5 (Ubuntu 22.04, Docker 28.3.3): API calls, Docker calls and the file reads under `/etc/dokploy`. The draft from it passed `berthy config validate` (Berthy v1.0.0, Kedgr's earlier name), after a fix that run found: Dokploy stores an R2 bucket's location hint (such as `OC`) as its region, and the draft now writes `auto` for R2.

Locally:

- 80 unit tests on Windows (Python 3.14) and WSL Ubuntu 20.04 (Python 3.8.10). The 6 file-mode tests run only on POSIX.
- `kedgr config validate` v3.0.0 on the `booking` and `shop` drafts and on the two-server draft from `shop-main` and `shop-db`.
- Compose 5.5.1 `config` and `config --hash`.
- The HTTP client against a local fake server.

Only against fixtures so far:

- the Cloudflare calls (tunnel routes);
- Dokploy databases, applications built from git and shared variables. The `shop` fixture covers these.
- remote servers and the multi-server draft. `shop-main` and `shop-db` cover these: the export's `server` fields, the merge, `servers` and `placement`. No live cluster yet.
