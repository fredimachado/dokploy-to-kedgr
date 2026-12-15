# dokploy-to-kedgr

Move a [Dokploy](https://dokploy.com) project to [Kedgr](https://github.com/fredimachado/kedgr), one project at a time.

Two scripts do the reading and the drafting:

- **`dokploy-export`** runs on the Dokploy server. It collects everything a migration needs about one Dokploy project and writes it to a folder. It only reads: GET requests to the Dokploy API, read-only Docker commands, and files under `/etc/dokploy`.
- **`dokploy-draft`** runs on your machine. It turns that folder into a draft `.kedgr/` folder (the manifest and one Compose file per Compose app), a `MIGRATION.md` checklist, and an optional secrets file for `kedgr secret import`.

The deploy itself stays with you and the `kedgr` CLI. The draft is a starting point: read its `MIGRATION.md` before you deploy anything.

A project whose services Dokploy spread over several servers becomes one Kedgr environment on a cluster of those servers (Kedgr v3.0.0 and later): export it on each server, and give the draft every export. See [A project on several servers](#a-project-on-several-servers).

Kedgr was called Berthy before v2.0.0. The scripts write Kedgr's names (`kedgr.yml`, `.kedgr/`, `KEDGR_*`), which Berthy does not read.

These scripts are not part of Kedgr. [REFERENCE.md](REFERENCE.md) explains where each piece of information comes from, how Dokploy concepts map to Kedgr, and what can't be automated.

## Contents

- [Requirements](#requirements)
- [The whole migration, step by step](#the-whole-migration-step-by-step)
  1. [Export the project on the Dokploy server](#1-export-the-project-on-the-dokploy-server)
  2. [Draft the Kedgr files](#2-draft-the-kedgr-files)
  3. [Work through MIGRATION.md](#3-work-through-migrationmd)
  4. [Add the environment to the server](#4-add-the-environment-to-the-server)
  5. [Store the secrets](#5-store-the-secrets)
  6. [Start the tunnel](#6-start-the-tunnel)
  7. [Rehearse with dry runs](#7-rehearse-with-dry-runs)
  8. [Cut over](#8-cut-over)
  9. [Check the result](#9-check-the-result)
  10. [Retire the Dokploy copy](#10-retire-the-dokploy-copy)
  11. [Remove Dokploy from the server](#11-remove-dokploy-from-the-server)
- [A project on several servers](#a-project-on-several-servers)
- [Options](#options)
- [What the export folder holds](#what-the-export-folder-holds)
- [Limits](#limits)
- [Tests](#tests)

## Requirements

**On the Dokploy server:** Python 3.8 or newer (standard library only) and the Docker CLI. Stock Ubuntu 20.04 and later has both once Dokploy is installed. You need root, because the export reads `/etc/dokploy` and the Docker socket.

**On your machine:** Python 3.8 or newer, and the [`kedgr` CLI](https://github.com/fredimachado/kedgr) v3.0.0 or newer. The draft sets `min_version: 3.0.0`, so an older CLI or agent refuses it. The draft reads the Compose files with PyYAML when it's installed. Without it, the draft works from the export's `docker compose config` output, so its Compose files come out in long form.

**Accounts and tokens:**

- A **Dokploy API key** whose user is an owner or admin. Create it in Dokploy under your profile settings, in the API/CLI section. A member sees less, and the export misses the backup destinations' keys.
- Optional: a **Cloudflare API token** with *Cloudflare Tunnel: Read*, so the export can read your tunnel's public hostnames. Without it the draft has no hostnames, and you add them by hand.

## The whole migration, step by step

The examples move a Dokploy project called **Shop** to a Kedgr project `shop` with the environment `prod`. Replace `user@dokploy-box` with your SSH login on the Dokploy server.

Commands marked **server** run on the Dokploy server. The others run on your machine, in bash, Git Bash or PowerShell; where the two shells differ, both forms are given.

### 1. Export the project on the Dokploy server

Copy the export script to the server:

```bash
scp dokploy-export user@dokploy-box:~/
```

On the server, open a root shell. `sudo` drops environment variables, so run the export from inside the root shell rather than as `sudo python3 …`:

```bash
# server
sudo -i
read -rs DOKPLOY_API_KEY && export DOKPLOY_API_KEY          # paste the key, press Enter
read -rs CLOUDFLARE_API_TOKEN && export CLOUDFLARE_API_TOKEN  # optional; paste, press Enter
python3 /home/user/dokploy-export --list
```

`--list` prints every project, its environments and its services. Use the exact project name it shows.

For a first look, export without secrets. The folder then holds no secret values, and you can read it and share it safely:

```bash
# server
python3 /home/user/dokploy-export --project "Shop" --out /home/user/shop-export
```

For the real migration, add `--include-secrets`. The secret values then go into `secrets/`, a folder only you can read; the rest of the export still holds names only:

```bash
# server
python3 /home/user/dokploy-export --project "Shop" --include-secrets --out /home/user/shop-export
```

Give the folder to your own user so `scp` can read it, and leave the root shell:

```bash
# server
chown -R user: /home/user/shop-export
exit
```

Copy it to your machine, then delete it and the script from the server:

```bash
mkdir -p migrations && cd migrations
scp -r user@dokploy-box:~/shop-export .
ssh user@dokploy-box rm -rf shop-export dokploy-export
```

`scp -r` names the copy after its destination when the destination doesn't exist yet, so copy into an existing folder as above. Otherwise `inventory.json` ends up one level higher than you expect.

Open `shop-export/inventory.json` and read `warnings` and `gaps` at the end before going on.

### 2. Draft the Kedgr files

```bash
python dokploy-draft shop-export --out shop-draft
```

It prints a summary such as `2 app(s), 2 job(s), 1 backup(s); 14 TODO(s), 0 blocker(s)` and writes:

| File | Contents |
|---|---|
| `shop-draft/.kedgr/kedgr.yml` | The Kedgr manifest. For a project on several Dokploy servers it also declares the `servers` and pins each app with `placement.server`. |
| `shop-draft/.kedgr/<app>.yml` | One Compose file per Dokploy Compose app or database. |
| `shop-draft/MIGRATION.md` | What became what, the TODO list (blockers first, then cutover steps, data, other), and every decision the draft made. |
| `shop-draft/kedgr-secrets.env` | Only with an export made with `--include-secrets`. Exactly the secrets the manifest reads, one `NAME=value` per line. |

Check that the draft is a valid manifest:

```bash
kedgr config validate -e prod --manifest-dir shop-draft/.kedgr
```

`config validate` can pass with TODOs still in the files, so don't stop here.

### 3. Work through MIGRATION.md

Open `shop-draft/MIGRATION.md` and go through every item. The ones that come up most:

- **Blockers.** An application Dokploy builds from git needs a CI build that pushes to a registry first, because Kedgr deploys images only. A Compose *stack* has no Kedgr equivalent.
- **Plain values.** Without `--include-secrets` the export doesn't record env values at all, so the draft marks each plain variable `TODO`. Fill them in, or export again with `--include-secrets`.
- **Time zone.** Dokploy ran schedules and backups in UTC unless you set one. The draft keeps UTC, so cron lines mean the same as before. If you set `timezone:` to your own zone, check each `schedule`.
- **Cleanup jobs.** Dokploy schedules that only delete old files often duplicate a setting the app has, such as a log retention limit. Drop the job and set that instead.
- **Volumes of image apps.** Kedgr names a role's volume `<project>-<env>_<name>`, so data in the old Dokploy volume doesn't carry over. Copy it during a stop window if it matters. Compose volumes carry over, because the draft keeps Dokploy's Compose project name.
- **Deploy order.** A role with a read-write volume deploys stop-first by default, with a short gap. `deploy.order: start-first` avoids the gap, and is safe when the app can share the volume with its next version for a few seconds (for example, log files appended in shared mode).

Then move `.kedgr/` into the app's repository. Kedgr finds `.kedgr/kedgr.yml` when you run commands from the repository root. Keep `kedgr-secrets.env` out of the repository.

### 4. Add the environment to the server

From the app's repository:

```bash
kedgr setup -e prod --host user@server --dry-run
kedgr setup -e prod --host user@server
```

On a server that has no Kedgr agent yet, add `--listen <private-address>:7710` to the first run. On a server whose agent already hosts another project, leave `--listen` out: setup adds the new environment beside the others and keeps the agent's address.

When the draft declares `servers`, run setup without `--host`. It sets up the server marked `agent: true` first, then joins the others. Read [A project on several servers](#a-project-on-several-servers) before you do: joining a server that Dokploy uses takes it out of Dokploy's hands.

Setup saves an admin token for the new environment. Steps 5 to 8 need it.

### 5. Store the secrets

Import the drafted secrets file:

```bash
kedgr secret import -e prod --dry-run < ../migrations/shop-draft/kedgr-secrets.env
kedgr secret import -e prod < ../migrations/shop-draft/kedgr-secrets.env
```

PowerShell has no `<` redirection. Use PowerShell 7, whose pipe is UTF-8 (Windows PowerShell 5.1 turns non-ASCII characters into `?`):

```powershell
Get-Content -Raw ..\migrations\shop-draft\kedgr-secrets.env | kedgr secret import -e prod
```

Then the values the file can't hold:

- **Registry passwords.** Dokploy doesn't give them back, so create a new read-only token. From the repository root, Kedgr files it under the registry the manifest names for that secret:
  ```bash
  kedgr secret set GHCR_TOKEN -e prod
  ```
  Elsewhere, add `--registry ghcr.io`.
- **Values with line breaks**, from the export's `secrets/multiline/`: `kedgr secret set NAME -e prod`, one at a time.
- **The Cloudflare token** for managed ingress, with *Cloudflare Tunnel: Edit* on the account and *DNS: Edit* on your zones. Kedgr prints a link to a prefilled form:
  ```bash
  kedgr secret set CLOUDFLARE_API_TOKEN -e prod
  ```

Check that nothing is missing:

```bash
kedgr secret list -e prod --manifest-dir .kedgr
```

Delete `kedgr-secrets.env` and the export's `secrets/` folder once the secrets are stored.

### 6. Start the tunnel

Skip this step if no app has `hostnames`. Fill in `ingress.cloudflare.account_id` and pin `image` to a cloudflared release, then:

```bash
kedgr ingress apply -e prod --dry-run
kedgr ingress apply -e prod
kedgr ingress status -e prod
```

This creates the tunnel and its connector. No hostname routes yet, so live traffic is untouched.

### 7. Rehearse with dry runs

Dry-run every app before changing anything, and read every line of each plan.

**A Compose app that Dokploy runs now** keeps its Compose project name, so Kedgr takes over the running containers. The draft changes them (another network, no published ports, no `container_name`), so Kedgr recreates them. For an app marked `stateful` (every Compose app with volumes, in the draft) that needs `--allow-recreate` and the admin token:

```bash
kedgr deploy worker -e prod --allow-recreate --dry-run
```

Expect `recreate` for its services and `keep` for its volumes. If the plan would *create* a volume, stop: the project name doesn't match. Don't add `--adopt`. Adoption only records a project that would not change, and refuses this one.

**An image app** is a new Swarm service. Give it a real version tag, and add `--replace-existing` when it has hostnames, so Kedgr may take over the DNS records the old tunnel uses:

```bash
kedgr deploy api -e prod --version <tag> --replace-existing --dry-run
```

**A Dokploy database** becomes a Compose app on the old data volume. Dokploy's database service must be stopped before Kedgr's first deploy, because both would open the same volume. `MIGRATION.md` names the service.

### 8. Cut over

Do one project at a time, and these steps back to back. Apps already on Kedgr can't reach apps still on Dokploy by name, and the other way round, so keep the gap short.

1. **In Dokploy, turn off Auto Deploy** for every app of the project. Otherwise a push redeploys Dokploy's copy, and for a Compose app that lands on the containers Kedgr just took over.
2. **Stop Dokploy's database services** of the project, if there are any.
3. **Deploy the apps** in dependency order: databases and other Compose apps first, then image apps. `kedgr deploy` without an app name refuses `--allow-recreate` and `--replace-existing`, so deploy each app on its own:
   ```bash
   kedgr deploy worker -e prod --allow-recreate
   kedgr deploy api -e prod --version <tag> --replace-existing
   ```
   The image app's deploy waits for its health check, routes its hostnames through Kedgr's tunnel and points the DNS records there. Dokploy's copy keeps serving until the records switch.
4. **In Dokploy, turn off the project's schedules and volume backups.** Kedgr's jobs and backups replace them; with both on, every job runs twice.

### 9. Check the result

```bash
kedgr ps -e prod
kedgr ingress status -e prod
kedgr logs api -e prod --tail 100
```

Open each hostname in a browser. Run each job and backup once, and check that each exits 0:

```bash
kedgr job run <job> -e prod
kedgr backup run <backup> -e prod
kedgr backup list -e prod
```

### 10. Retire the Dokploy copy

Once the Kedgr copy has run cleanly for a while:

- **Stop the old image apps in Dokploy.** Keep them for a few days as a way back, then delete them.
- **Never press Stop, Redeploy or Delete on a Compose app or database whose project name Kedgr took over.** Dokploy runs `docker compose -p <name> stop`, `up` or `down` on that project, which acts on Kedgr's containers, and Delete with "delete volumes" ticked removes the data. Leave those entries in Dokploy, with Auto Deploy off, until you retire the Dokploy server.
- **Remove the old tunnel routes** for hostnames Kedgr now serves: in the Cloudflare dashboard, open the old tunnel and delete those public hostnames. **Keep the DNS records** if Cloudflare offers to delete them, because they now point at Kedgr's tunnel.
- **Keep Dokploy's daily Docker cleanup off** while Kedgr shares the server. It runs `docker image prune --all`, which removes the images Kedgr keeps for rollbacks. The export's `dokploy.docker_cleanup_enabled` shows its state.
- **Remove old image-app volumes** with `docker volume rm` once you no longer need their data.

### 11. Remove Dokploy from the server

Once every project on the server runs on Kedgr, Dokploy itself can go. **Don't follow Dokploy's uninstall guide on a server Kedgr shares.** Three of its steps break Kedgr:

- `docker swarm leave --force` stops every Kedgr service, because Kedgr's agent runs in the Swarm Dokploy created.
- `docker network remove ingress` removes the Swarm's ingress network, which Kedgr's services use too.
- The `prune` commands remove the images Kedgr keeps for rollbacks, and every volume no running container uses at that moment, old data and Kedgr's included.

Remove Dokploy's parts one by one instead, and check the output of each step before the next.

**1. Check that nothing else depends on Dokploy.** Only Dokploy's own containers should mount `/etc/dokploy`, and only they should be on `dokploy-network`. The last command shows the volumes Dokploy's services use, which you remove in step 4. Their names vary between installs, and may not match the ones in Dokploy's guide.

```bash
# server
docker ps -aq | xargs docker inspect -f '{{.Name}} {{range .Mounts}}{{.Source}} {{end}}' | grep /etc/dokploy
docker service ls -q | xargs docker service inspect -f '{{.Spec.Name}} {{range .Spec.TaskTemplate.ContainerSpec.Mounts}}{{.Source}} {{end}}' | grep /etc/dokploy
docker network inspect dokploy-network -f '{{range .Containers}}{{.Name}} {{end}}'
docker service inspect dokploy dokploy-postgres dokploy-redis -f '{{.Spec.Name}}: {{range .Spec.TaskTemplate.ContainerSpec.Mounts}}{{.Source}} {{end}}'
```

`dokploy-redis` exists only on installs older than v0.29.9; leave it out of the commands if `docker service ls` doesn't list it.

**2. Remove the old app services.** `docker service ls` lists Dokploy's applications and databases under their `appName` (such as `shop-web-a1b2c3`), most of them scaled to 0 after the cutover. Remove each one. Their volumes stay.

```bash
# server
docker service rm <appName> ...
```

**3. Remove Dokploy's services and its Traefik container.** The dashboard goes offline. Apps on Kedgr keep running, because their traffic goes through Kedgr's tunnel.

```bash
# server
docker service rm dokploy dokploy-postgres dokploy-redis
docker container rm -f dokploy-traefik
```

**4. Back up Dokploy's database, then remove its volumes.** Use the names step 1 printed. `docker volume rm` without `-f` refuses a volume still in use.

```bash
# server
docker run --rm -v dokploy-postgres-database:/v -v "$HOME":/b alpine tar czf /b/dokploy-postgres.tgz -C /v .
docker volume rm dokploy-postgres-database redis-data-volume dokploy-docker-config
```

**5. Remove Dokploy's network and set its folder aside.** Delete the folder once you're sure you need nothing from it.

```bash
# server
docker network rm dokploy-network
sudo mv /etc/dokploy /root/dokploy-etc-old
```

**6. Check that Kedgr's apps still run:** `docker service ls`, `kedgr ps -e <env>`, and each hostname in a browser. Then close Dokploy's port 3000 in the firewall, and delete Dokploy's old tunnel in Cloudflare if it has no routes left.

**Leftovers.** The old app volumes from step 2, the renamed image-app volumes of step 10, and anonymous volumes from old containers remain. Remove the named ones with `docker volume rm` once you no longer need their data. After that, `docker volume prune` (without `--all`) removes only anonymous volumes no container uses. Don't run `docker image prune --all` or `docker system prune`.

## A project on several servers

Dokploy can run a project's services on remote servers, each with its own Docker Swarm. Kedgr v3.0.0 runs one environment on a cluster of servers: one runs the agent, the others join its Swarm and run `kedgr node`. The draft maps one to the other.

**Export on every server.** Run `dokploy-export` on each server that runs services of the project, as in step 1. On a remote server, point `--url` at your Dokploy, because Dokploy doesn't listen on that machine:

```bash
# server: each remote Dokploy server
python3 /home/user/dokploy-export --project "Shop" --include-secrets --url https://dokploy.example.com --out /home/user/shop-export-db
```

To find the servers, export on Dokploy's own host first: its `gaps` name each service that runs on another Dokploy server, with that server's name and address.

**Draft from all of them.** Give the draft every export, Dokploy's own host first:

```bash
python dokploy-draft shop-export shop-export-db --out shop-draft
```

It takes each service from the export of the server that runs it. Export every server with `--include-secrets`, or none: the draft matches secret names between the exports by value, so two exports that use one name for different values get two secrets (`TOKEN` and `TOKEN_2`).

The manifest then has:

- `servers`: one entry per Dokploy server, keyed `dokploy` for Dokploy's own host and by name for the others. `agent: true` goes on Dokploy's host when the project uses it, because its Swarm is the one that stays.
- `placement.server` on every app, naming the server it ran on. Kedgr requires it for Compose apps and roles with volumes. An image app without data may use `placement.labels` or `placement.every_server` instead.
- `min_version: 3.0.0`.

**Before setup**, work through the `server` items in `MIGRATION.md`:

- **Addresses.** Set each `servers.<name>.address` to the server's private or VPN address. The draft fills in the address Dokploy has, which is often public.
- **Firewall.** Allow 2377/tcp, 7946/tcp and udp, 4789/udp and ESP (IP protocol 50) between the servers, and 7711/tcp from the agent's server to the others, on private addresses only.
- **Docker.** Every server needs the same Docker build (version, commit and platform). Setup refuses to join one that differs.
- **Dokploy's Swarm.** Dokploy made each remote server a Swarm manager of its own, and setup refuses a server in another Swarm. Joining it takes `docker swarm leave --force` on that server, which stops every Swarm service Dokploy runs there (applications and databases of every project) and cuts its Compose apps off `dokploy-network`. Move Dokploy's other projects off that server first, or make it the last step of its cutover.
- **Databases on a non-agent server.** `kedgr node` handles only volumes that Kedgr labelled or that belong to a Compose project Kedgr deployed. A Dokploy database volume has neither, so a deploy or backup there may refuse it as "not created by Kedgr". Rehearse with `--dry-run`; the user guide's "Copy an unlabelled volume into a Kedgr volume" covers the copy.

Then set up the cluster from the app's repository:

```bash
kedgr setup -e prod --dry-run
kedgr setup -e prod
kedgr server list -e prod
```

Steps 5 to 10 stay the same. Turn off Dokploy's Docker cleanup on every server Kedgr uses: the draft adds a TODO for each remote server where it's on.

## Options

### dokploy-export

| Option | Meaning |
|---|---|
| `--list` | Print projects, environments and services, then exit. |
| `--project NAME` | Dokploy project name (any case) or id. |
| `--environment NAME` | Dokploy environment name or id. Needed when more than one environment of the project has services. |
| `--out DIR` | Folder to create. It must not exist or must be empty. Default `./dokploy-export-<project>-<time>`. |
| `--include-secrets` | Also write secret values to `<out>/secrets/`. |
| `--url URL` | Dokploy URL. Default `$DOKPLOY_URL`, else `http://127.0.0.1:3000`, where Dokploy listens on its own server. |
| `--api-key-file FILE` | Read the key from a file instead of `$DOKPLOY_API_KEY`. Never pass the key as an argument: arguments show in `ps`. |
| `--insecure` | Skip TLS verification of `--url`. |
| `--no-docker` | Read the API only. The inventory then lacks running images, health checks, ports, volumes and the deployed Compose files. |
| `--no-sizes` | Skip measuring volume sizes. |

Environment variables: `DOKPLOY_API_KEY` (required unless `--api-key-file`), `DOKPLOY_URL`, and `CLOUDFLARE_API_TOKEN` (optional, *Cloudflare Tunnel: Read*).

**Remote servers.** The export reads Docker on the machine it runs on, so run it on each server that runs services of the project, with `--url` pointing at Dokploy. See [A project on several servers](#a-project-on-several-servers).

### dokploy-draft

| Option | Meaning |
|---|---|
| `EXPORT_DIR ...` | One export folder, or one per Dokploy server the project runs on. |
| `--out DIR` | Folder to write. It must not exist or must be empty. |
| `--project NAME` | Kedgr project name. Default: the Dokploy project name in lowercase letters and digits (`My Shop` becomes `myshop`). |
| `--env NAME` | Kedgr environment. Default `prod` for Dokploy's `production`, else the Dokploy environment name. |

## What the export folder holds

| Path | Contents |
|---|---|
| `inventory.json` | Everything about the project, without secret values: applications, Compose apps, databases, env names and how each looks (secret or not, which service names it mentions), mounts, ports, domains, schedules, backups, destinations, registries, cloudflared connectors and their routes, host ports, the Dokploy settings that matter (version, time zone, Docker cleanup), each service's Dokploy `server` (name, address, SSH user and port; `null` for Dokploy's own host), and `warnings` and `gaps`. |
| `compose/<appName>/` | The Compose file as Dokploy deployed it (Dokploy rewrites the repository's file at deploy time), and `config.json` from `docker compose config --no-interpolate`. A secret written literally in a file becomes `<<secret:NAME>>`. |
| `docker/services/`, `docker/containers/` | `docker inspect` of the project's services and containers, with each `Env` entry cut to `NAME=<redacted>`. |
| `secrets/secrets.env` | Only with `--include-secrets`. One `NAME=value` line per value, with a comment saying where it came from. |
| `secrets/registry/NAME` | A registry password, for `kedgr secret set NAME`. |
| `secrets/multiline/NAME` | A value with line breaks, to set by hand. |
| `secrets/files/...` | The content of Dokploy file mounts. |

The folder is created with mode 0700 and every file in it with 0600.

Equal secret values share one name. When a Compose app's `API_KEY` holds the same value as an application's `Api__Key`, the inventory lists one secret and both env entries point to it. `TUNNEL_TOKEN` and names that start with `KEDGR_` are reserved in Kedgr, so the export files them as `DOKPLOY_TUNNEL_TOKEN` and so on.

## Limits

- Tested against Dokploy v0.30.5 on a live server and v0.31.8 from its source. Other versions may return a different API shape; the export stops with the endpoint that failed.
- Drafts are checked with `kedgr config validate` v3.0.0. The multi-server draft has been checked against fixtures only, not a live cluster.
- Traefik features (paths, middlewares, redirects, basic auth) have no Kedgr equivalent. The draft lists them in `MIGRATION.md`.
- Dokploy registry passwords can't be read back. Create new tokens.
- See [REFERENCE.md](REFERENCE.md) for the full mapping and what can't be automated.

## Tests

```bash
python -m unittest discover -s tests -v
python tests/make_fixtures.py          # rewrites tests/fixtures/ from the generator
python3 tests/smoke_real_docker.py     # read-only Docker calls against the local daemon
```

The tests run both scripts against the fixtures: `booking` (an image application with a volume, schedules and an R2 backup, plus a Compose app), `shop` (an app Dokploy builds from git, a Dokploy Postgres with a database backup, shared variables, and a cloudflared Compose app), and `shop-main` with `shop-db`, the same project with its Postgres on a remote Dokploy server, exported on each host and drafted together. They check that no secret value appears outside the secrets files, on stdout or on stderr, plus the file modes, the format of the secrets files, and the draft's key decisions. When a `kedgr` CLI is on the PATH, they also run `kedgr config validate` on the drafts.

## License

MIT. See [LICENSE](LICENSE).
