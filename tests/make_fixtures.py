#!/usr/bin/env python3
"""Write the test fixtures: what dokploy-export would read on two Dokploy boxes.

The shapes follow Dokploy v0.31.8 (packages/server/src/db/schema and the tRPC
routers) and Docker 28 inspect output. All secret values are fake and start
with "fake" or "ghp_fake", so a test can grep for them.

booking: one application (image from GHCR, published port, volume, two
schedules, a volume backup to R2), one Compose app from git (container_name,
published port, dokploy-network, named volumes), and a cloudflared container
with a token. This is the shape of the Booking project.

shop: an application Dokploy builds from git, a Dokploy-managed Postgres
with a database backup, project-level shared variables, and a Compose
cloudflared app with TUNNEL_TOKEN.

Run: python tests/make_fixtures.py  (rewrites tests/fixtures/)
"""

import base64
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "fixtures")

NS = 1_000_000_000
ACCOUNT = "0123456789abcdef0123456789abcdef"


def write(base, rel, data):
    path = os.path.join(base, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        if isinstance(data, str) and not rel.endswith(".json"):
            f.write(data)
        else:
            json.dump(data, f, indent=2)
            f.write("\n")


def tunnel_token(tunnel_id):
    raw = json.dumps({"a": ACCOUNT, "t": tunnel_id, "s": "ZmFrZS10dW5uZWwtc2VjcmV0LWZvci10ZXN0cw=="}, separators=(",", ":"))
    return base64.b64encode(raw.encode()).decode()


def dokploy_labels(project_id, project, env_id, env, app_id, app, service=None):
    labels = {
        "dokploy.organization.id": "org-fixture",
        "dokploy.project.id": project_id, "dokploy.project": project,
        "dokploy.environment.id": env_id, "dokploy.environment": env,
        "dokploy.application.id": app_id, "dokploy.application": app,
    }
    if service:
        labels["dokploy.service"] = service
    return labels


def swarm_service(sid, name, image, env, labels, mounts=(), ports=(), health=None, networks=("net-dokploy",), replicas=1, order=None):
    spec = {
        "Name": name, "Labels": {},
        "TaskTemplate": {
            "ContainerSpec": {"Image": image, "Labels": labels, "Env": env, "Mounts": list(mounts), "Isolation": "default"},
            "Resources": {"Limits": {}, "Reservations": {}},
            "RestartPolicy": {"Condition": "on-failure", "Delay": 5 * NS, "MaxAttempts": 10},
            "Placement": {}, "Networks": [{"Target": n} for n in networks], "ForceUpdate": 3, "Runtime": "container"},
        "Mode": {"Replicated": {"Replicas": replicas}},
        "UpdateConfig": {"Parallelism": 1, "FailureAction": "pause", "Order": order or "stop-first"},
        "EndpointSpec": {"Mode": "vip", "Ports": list(ports)},
    }
    if health:
        spec["TaskTemplate"]["ContainerSpec"]["Healthcheck"] = health
    return {"ID": sid, "Version": {"Index": 1234}, "CreatedAt": "2026-06-01T10:00:00Z", "UpdatedAt": "2026-11-20T10:00:00Z",
            "Spec": spec, "Endpoint": {"Spec": spec["EndpointSpec"]}}


def task_container(cid, service, slot, image_id, image, env, health="healthy", networks=None, mounts=()):
    return {
        "Id": cid, "Name": "/%s.%d.%s" % (service, slot, cid[:25]), "Created": "2026-11-20T10:00:05Z",
        "Image": image_id,
        "State": {"Status": "running", "Running": True, "Health": {"Status": health} if health else None},
        "Config": {"Image": image, "Env": env, "Labels": {"com.docker.swarm.service.name": service,
                                                           "com.docker.swarm.task.name": "%s.%d" % (service, slot)}},
        "HostConfig": {"NetworkMode": "default", "RestartPolicy": {"Name": "no"}},
        "NetworkSettings": {"Ports": {}, "Networks": networks or {"dokploy-network": {"Aliases": [], "DNSNames": [service]}}},
        "Mounts": list(mounts),
    }


def compose_container(cid, name, project, service, image, image_id, env, workdir, files, env_file, config_hash, labels_extra,
                      ports=None, networks=None, mounts=(), network_mode=None, cmd=None, restart="always"):
    labels = {
        "com.docker.compose.project": project, "com.docker.compose.service": service,
        "com.docker.compose.container-number": "1", "com.docker.compose.oneoff": "False",
        "com.docker.compose.config-hash": config_hash, "com.docker.compose.version": "2.40.3",
        "com.docker.compose.project.config_files": ",".join(files),
        "com.docker.compose.project.working_dir": workdir,
        "com.docker.compose.project.environment_file": env_file,
    }
    labels.update(labels_extra)
    return {
        "Id": cid, "Name": "/" + name, "Created": "2026-11-21T09:00:00Z", "Image": image_id,
        "State": {"Status": "running", "Running": True, "Health": {"Status": "healthy"}},
        "Config": {"Image": image, "Env": env, "Labels": labels, "Cmd": cmd},
        "HostConfig": {"NetworkMode": network_mode or "dokploy-network", "RestartPolicy": {"Name": restart}},
        "NetworkSettings": {"Ports": ports or {}, "Networks": networks or {}},
        "Mounts": list(mounts),
    }


def volume(name, project=None, key=None):
    labels = {}
    if project:
        labels = {"com.docker.compose.project": project, "com.docker.compose.volume": key, "com.docker.compose.version": "2.40.3"}
    return {"Name": name, "Driver": "local", "Mountpoint": "/var/lib/docker/volumes/%s/_data" % name,
            "Labels": labels, "Options": None, "Scope": "local", "CreatedAt": "2026-03-02T11:00:00Z"}


DOKPLOY_SERVICES = [
    swarm_service("svc-dokploy", "dokploy", "dokploy/dokploy:v0.31.8",
                  ["ADVERTISE_ADDR=10.0.0.5", "BETTER_AUTH_SECRET_FILE=/run/secrets/dokploy_auth_secret"],
                  {}, ports=[{"Protocol": "tcp", "TargetPort": 3000, "PublishedPort": 3000, "PublishMode": "host"}]),
    swarm_service("svc-dokploy-postgres", "dokploy-postgres", "postgres:16", ["POSTGRES_USER=dokploy", "POSTGRES_DB=dokploy",
                  "POSTGRES_PASSWORD_FILE=/run/secrets/dokploy_postgres_password"], {}),
    swarm_service("svc-dokploy-redis", "dokploy-redis", "redis:7", [], {}),
]
NETWORKS = [
    {"Name": "dokploy-network", "Id": "net-dokploy", "Driver": "overlay", "Scope": "swarm", "Attachable": True},
    {"Name": "ingress", "Id": "net-ingress", "Driver": "overlay", "Scope": "swarm"},
    {"Name": "bridge", "Id": "net-bridge", "Driver": "bridge", "Scope": "local"},
    {"Name": "host", "Id": "net-host", "Driver": "host", "Scope": "local"},
]
INFO = {"ServerVersion": "28.5.1", "OperatingSystem": "Ubuntu 24.04.3 LTS", "LoggingDriver": "json-file",
        "DockerRootDir": "/var/lib/docker", "Swarm": {"LocalNodeState": "active", "ControlAvailable": True, "Nodes": 1}}


# ---------------------------------------------------------------------------
# Booking


def booking():
    base = os.path.join(ROOT, "booking")
    shutil.rmtree(base, ignore_errors=True)
    P, E = "prj-booking", "env-booking-prod"
    API_ID, WAHA_ID = "app-booking-api", "cmp-booking-waha"
    API, WAHA = "booking-api-x7k2qd", "booking-waha-m3p9tz"
    secrets = {
        "Jwt__IssuerSigningKey": "fakeJwtSigningKeyQ2FyZGlvVGVubmlzSnd0MDEyMzQ1Njc4OQ",
        "PushServiceClient__PrivateKey": "fakeVapidPriv8sK2mQ9xT4bN7vL1cR5wZ3yH6jF0dG",
        "SessionSigningSettings__SecretKey": "fake-session-7f3a9c2e8b1d4f6a0c5e9b3d7a1f4c8e",
        "ScheduleProcess__ApiKey": "fake-sched-key-4b8e1f9a2c7d3e6b0a5f8c1d9e2b7a4f",
        "WhatsAppWebhook__Password": "fake-hook-pass-9Xq2Lm7Rt4Vw",
        "Waha__ApiKey": "fake-waha-key-2d9f4b7e1a8c3f6d0b5e9a2c7f4d1b8e",
    }
    api_env = "\n".join([
        "AllowedHosts=api.booking.example.com;localhost;127.0.0.1;booking-api-x7k2qd",
        "ConnectionStrings__Database=User Id=postgres.abcdefghijklmnopqrst;Server=aws-0-eu-central-1.pooler.supabase.com;"
        "Port=5432;Database=postgres;Password=fake-db-pw-Hx83kQ2m",
        "Jwt__IssuerSigningKey=" + secrets["Jwt__IssuerSigningKey"],
        "PushServiceClient__PrivateKey=" + secrets["PushServiceClient__PrivateKey"],
        "SessionSigningSettings__SecretKey=" + secrets["SessionSigningSettings__SecretKey"],
        "ScheduleProcess__ApiKey=" + secrets["ScheduleProcess__ApiKey"],
        "WhatsAppWebhook__User=whatsapp",
        "WhatsAppWebhook__Password=" + secrets["WhatsAppWebhook__Password"],
        "Waha__BaseUrl=http://waha:3000",
        "Waha__ApiKey=" + secrets["Waha__ApiKey"],
        "TZ=Europe/Lisbon",
    ])
    hook_headers = "Authorization:Basic d2hhdHNhcHA6ZmFrZS1ob29rLXBhc3MtOVhxMkxtN1J0NFZ3"
    waha_env = "\n".join([
        "WHATSAPP_HOOK_URL=http://booking-api-x7k2qd:8080/admin/whatsapp-webhook",
        "WHATSAPP_HOOK_CUSTOM_HEADERS=" + hook_headers,
        "WAHA_API_KEY=" + secrets["Waha__ApiKey"],
    ])
    project_row = {"projectId": P, "name": "Booking", "description": None, "createdAt": "2026-03-01T00:00:00.000Z",
                   "organizationId": "org-fixture", "env": ""}
    env_row = {"environmentId": E, "name": "production", "description": "Default production environment",
               "createdAt": "2026-03-01T00:00:00.000Z", "env": "", "projectId": P, "isDefault": True}
    write(base, "api/settings.getDokployVersion.json", "v0.31.8")
    write(base, "api/settings.getWebServerSettings.json", {
        "id": "wss1", "serverIp": "10.0.0.5", "certificateType": "none", "https": False, "host": None,
        "letsEncryptEmail": None, "enableDockerCleanup": True, "logCleanupCron": "0 0 * * *"})
    write(base, "api/project.all.json", [
        dict(project_row, environments=[{
            "environmentId": E, "name": "production", "isDefault": True,
            "applications": [{"applicationId": API_ID, "name": "booking-api", "applicationStatus": "done"}],
            "compose": [{"composeId": WAHA_ID, "name": "booking-waha", "composeStatus": "done"}],
            "postgres": [], "mysql": [], "mariadb": [], "mongo": [], "redis": [], "libsql": []}], projectTags=[]),
        {"projectId": "prj-other", "name": "Other Project", "description": None, "createdAt": "2026-01-01T00:00:00.000Z",
         "organizationId": "org-fixture", "env": "",
         "environments": [{"environmentId": "env-other", "name": "production", "isDefault": True, "applications": [],
                           "compose": [], "postgres": [], "mysql": [], "mariadb": [], "mongo": [], "redis": [], "libsql": []}],
         "projectTags": []},
    ])
    write(base, "api/environment.one__environmentId=%s.json" % E, dict(env_row, project=project_row))
    write(base, "api/application.one__applicationId=%s.json" % API_ID, {
        "applicationId": API_ID, "name": "booking-api", "appName": API, "description": None,
        "env": api_env, "previewEnv": None, "buildArgs": None, "buildSecrets": None,
        "memoryReservation": None, "memoryLimit": None, "cpuReservation": None, "cpuLimit": None, "shmSize": None,
        "title": None, "enabled": None, "subtitle": None, "command": None, "args": None,
        "refreshToken": None, "sourceType": "docker", "cleanCache": False,
        "repository": None, "owner": None, "branch": None, "buildPath": "/", "triggerType": "push", "autoDeploy": True,
        "username": "acme", "password": "ghp_fakeGhcrToken0123456789abcdefABCDEF",
        "dockerImage": "ghcr.io/acme/booking-api:latest", "registryUrl": "ghcr.io",
        "customGitUrl": None, "customGitBranch": None, "customGitBuildPath": None, "customGitSSHKeyId": None,
        "dockerfile": "Dockerfile", "dockerContextPath": None, "dockerBuildStage": None, "dropBuildPath": None,
        "healthCheckSwarm": {"Test": ["CMD", "curl", "-f", "http://localhost:8080/health"], "Interval": 30 * NS,
                             "Timeout": 3 * NS, "StartPeriod": 30 * NS, "Retries": 3},
        "restartPolicySwarm": None, "placementSwarm": None,
        "updateConfigSwarm": {"Parallelism": 1, "Order": "start-first"}, "rollbackConfigSwarm": None,
        "modeSwarm": None, "labelsSwarm": None, "networkSwarm": None, "stopGracePeriodSwarm": None,
        "endpointSpecSwarm": None, "logDriverSwarm": None, "ulimitsSwarm": None,
        "replicas": 1, "applicationStatus": "done", "buildType": "dockerfile", "createEnvFile": True,
        "createdAt": "2026-03-01T00:00:00.000Z", "registryId": None, "environmentId": E, "serverId": None,
        "networkIds": [], "detachDokployNetwork": False, "isPreviewDeploymentsActive": False,
        "environment": dict(env_row, project=project_row),
        "domains": [],
        "deployments": [{"deploymentId": "dep1", "title": "Manual deployment", "status": "done",
                         "logPath": "/etc/dokploy/logs/%s/x.log" % API, "createdAt": "2026-11-20T10:00:00.000Z"}],
        "mounts": [{"mountId": "mnt-api-logs", "type": "volume", "hostPath": None, "volumeName": "booking-api-logs",
                    "filePath": None, "content": None, "serviceType": "application", "mountPath": "/app/.logs",
                    "applicationId": API_ID}],
        "redirects": [], "security": [],
        "ports": [{"portId": "prt1", "publishedPort": 5143, "publishMode": "ingress", "targetPort": 8080,
                   "protocol": "tcp", "applicationId": API_ID}],
        "server": None, "previewDeployments": [], "registry": None, "buildRegistry": None, "rollbackRegistry": None,
        "hasGitProviderAccess": True, "unauthorizedProvider": None,
    })
    write(base, "api/compose.one__composeId=%s.json" % WAHA_ID, {
        "composeId": WAHA_ID, "name": "booking-waha", "appName": WAHA, "description": None,
        "env": waha_env, "composeFile": "", "refreshToken": None, "sourceType": "github", "composeType": "docker-compose",
        "repository": "Booking", "owner": "acme", "branch": "main", "autoDeploy": True,
        "command": "", "createEnvFile": True, "enableSubmodules": False,
        "composePath": "infra/waha/docker-compose.yml", "suffix": "", "randomize": False,
        "isolatedDeployment": False, "isolatedDeploymentsVolume": False, "pullImages": False,
        "triggerType": "push", "composeStatus": "done", "environmentId": E, "createdAt": "2026-03-02T00:00:00.000Z",
        "watchPaths": [], "githubId": "gh1", "serverId": None, "serviceNetworks": [],
        "environment": dict(env_row, project=project_row),
        "deployments": [], "mounts": [], "domains": [], "backups": [],
        "github": {"githubId": "gh1", "githubAppName": "dokploy-fixture", "gitProviderId": "gp1"},
        "hasGitProviderAccess": True, "unauthorizedProvider": None,
    })
    write(base, "api/schedule.list__id=%s__scheduleType=application.json" % API_ID, [
        {"scheduleId": "sch-hourly", "name": "Run schedule process", "description": None, "cronExpression": "0 * * * *",
         "appName": "schedule-x1", "serviceName": None, "shellType": "bash", "scheduleType": "application",
         "command": 'curl -X POST http://localhost:8080/admin/run-schedule-process -H "X-Api-Key: %s"' % secrets["ScheduleProcess__ApiKey"],
         "script": None, "applicationId": API_ID, "composeId": None, "serverId": None, "userId": None,
         "enabled": True, "timezone": None, "createdAt": "2026-03-05T00:00:00.000Z",
         "application": {"applicationId": API_ID, "appName": API, "name": "booking-api", "serverId": None},
         "server": None, "compose": None,
         "deployments": [{"deploymentId": "d9", "status": "done", "createdAt": "2026-12-04T23:00:00.000Z"}]},
        {"scheduleId": "sch-logs", "name": "Delete old logs", "description": None, "cronExpression": "0 0 * * *",
         "appName": "schedule-x2", "serviceName": None, "shellType": "bash", "scheduleType": "application",
         "command": 'find /app/.logs -type f -name "*.txt" -mtime +1 -exec rm {} \\;',
         "script": None, "applicationId": API_ID, "composeId": None, "serverId": None, "userId": None,
         "enabled": True, "timezone": None, "createdAt": "2026-03-05T00:00:00.000Z",
         "application": {"applicationId": API_ID, "appName": API, "name": "booking-api", "serverId": None},
         "server": None, "compose": None, "deployments": []},
    ])
    write(base, "api/schedule.list__id=%s__scheduleType=compose.json" % WAHA_ID, [])
    write(base, "api/volumeBackups.list__id=%s__volumeBackupType=application.json" % API_ID, [
        {"volumeBackupId": "vb1", "name": "Daily backup", "volumeName": "booking-api-logs", "prefix": "booking",
         "serviceType": "application", "appName": "volumeBackup-x1", "serviceName": None, "turnOff": False,
         "cronExpression": "0 1 * * *", "keepLatestCount": None, "enabled": True, "applicationId": API_ID,
         "createdAt": "2026-03-06T00:00:00.000Z", "destinationId": "dst-r2",
         "application": {"applicationId": API_ID, "appName": API, "serverId": None}}])
    write(base, "api/volumeBackups.list__id=%s__volumeBackupType=compose.json" % WAHA_ID, [])
    write(base, "api/destination.all.json", [
        {"destinationId": "dst-r2", "name": "R2", "provider": "Cloudflare", "accessKey": "fakeR2AccessKey0123456789abcdef",
         "secretAccessKey": "fakeR2SecretKey0123456789abcdef0123456789abcdef0123", "bucket": "booking-logs",
         # A real Dokploy v0.30.5 stores the R2 location hint here ("OC"), not "auto".
         "region": "OC", "endpoint": "https://%s.r2.cloudflarestorage.com" % ACCOUNT, "additionalFlags": [],
         "encryptionEnabled": False, "encryptionKey": None, "organizationId": "org-fixture",
         "createdAt": "2026-03-06T00:00:00.000Z"},
        {"destinationId": "dst-other", "name": "Other bucket", "provider": "AWS", "accessKey": "fakeOtherAccessKey",
         "secretAccessKey": "fakeOtherSecretKey0123456789", "bucket": "other", "region": "us-east-1",
         "endpoint": "https://s3.amazonaws.com", "additionalFlags": [], "encryptionEnabled": False, "encryptionKey": None,
         "organizationId": "org-fixture", "createdAt": "2026-03-06T00:00:00.000Z"}])
    write(base, "api/registry.all.json", [])

    # Docker
    api_labels = dokploy_labels(P, "Booking", E, "production", API_ID, "booking-api")
    api_running_env = [l for l in api_env.split("\n")]
    api_svc = swarm_service(
        "svc-booking-api", API, "ghcr.io/acme/booking-api:latest", api_running_env, api_labels,
        mounts=[{"Type": "volume", "Source": "booking-api-logs", "Target": "/app/.logs"}],
        ports=[{"Protocol": "tcp", "TargetPort": 8080, "PublishedPort": 5143, "PublishMode": "ingress"}],
        health={"Test": ["CMD", "curl", "-f", "http://localhost:8080/health"], "Interval": 30 * NS, "Timeout": 3 * NS,
                "StartPeriod": 30 * NS, "Retries": 3},
        order="start-first")
    write(base, "docker/info.json", INFO)
    write(base, "docker/networks.json", NETWORKS)
    write(base, "docker/services.json", DOKPLOY_SERVICES + [api_svc])
    code = "/etc/dokploy/compose/%s/code" % WAHA
    workdir = code + "/infra/waha"
    files = [workdir + "/docker-compose.yml"]
    waha_labels = dokploy_labels(P, "Booking", E, "production", WAHA_ID, "booking-waha", "waha")
    waha_image = "devlikeapro/waha:latest-2026.9.1@sha256:41283bd89922ec3f722e5a772b844c451634d4aa72e9c34043c3480184f970fe"
    containers = [
        task_container("c0ffee01api0000000000000000000000000000000000000000000000000001", API, 1,
                       "sha256:1111111111111111111111111111111111111111111111111111111111111111",
                       "ghcr.io/acme/booking-api:latest", api_running_env + ["PATH=/usr/local/sbin:/usr/bin"],
                       mounts=[{"Type": "volume", "Name": "booking-api-logs", "Source": "/var/lib/docker/volumes/booking-api-logs/_data",
                                "Destination": "/app/.logs", "RW": True}]),
        compose_container(
            "c0ffee02aaaa000000000000000000000000000000000000000000000000002", "waha", WAHA, "waha", waha_image,
            "sha256:2222222222222222222222222222222222222222222222222222222222222222",
            ["WHATSAPP_HOOK_URL=http://booking-api-x7k2qd:8080/admin/whatsapp-webhook",
             "WHATSAPP_HOOK_CUSTOM_HEADERS=" + hook_headers, "WAHA_API_KEY=" + secrets["Waha__ApiKey"],
             "WAHA_DASHBOARD_NO_PASSWORD=true", "WHATSAPP_SWAGGER_NO_PASSWORD=true", "WHATSAPP_DEFAULT_ENGINE=NOWEB",
             "WHATSAPP_RESTART_ALL_SESSIONS=true", "WAHA_AUTO_START_DELAY_SECONDS=5", "WAHA_RESTART_ALL_SESSIONS=true",
             "WHATSAPP_HOOK_EVENTS=session.status", "WHATSAPP_FILES_LIFETIME=0", "WHATSAPP_FILES_FOLDER=/app/.media",
             "PATH=/usr/local/bin:/usr/bin"],
            workdir, files, workdir + "/.env", "f01b5d5c8d3d7e50cec7ca5c1e93c73aafb4df48a56abea0138b3bb55c824333", waha_labels,
            ports={"3000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "33000"}, {"HostIp": "::", "HostPort": "33000"}]},
            networks={"dokploy-network": {"Aliases": ["waha", "waha"], "DNSNames": ["waha", "c0ffee02aaaa", "waha"]}},
            mounts=[{"Type": "volume", "Name": WAHA + "_sessions", "Source": "/var/lib/docker/volumes/%s_sessions/_data" % WAHA,
                     "Destination": "/app/.sessions", "RW": True},
                    {"Type": "volume", "Name": WAHA + "_media", "Source": "/var/lib/docker/volumes/%s_media/_data" % WAHA,
                     "Destination": "/app/.media", "RW": True}]),
        {"Id": "c0ffee03cfd0000000000000000000000000000000000000000000000000003", "Name": "/cloudflared",
         "Created": "2026-03-01T12:00:00Z", "Image": "sha256:3333333333333333333333333333333333333333333333333333333333333333",
         "State": {"Status": "running", "Running": True},
         "Config": {"Image": "cloudflare/cloudflared:2025.10.0", "Env": ["PATH=/usr/local/bin"], "Labels": {},
                    "Entrypoint": ["cloudflared", "--no-autoupdate"],
                    "Cmd": ["tunnel", "run", "--token", tunnel_token("6f1c2b4a-8d3e-4f5a-9b7c-1e2d3f4a5b6c")]},
         "HostConfig": {"NetworkMode": "host", "RestartPolicy": {"Name": "unless-stopped"}},
         "NetworkSettings": {"Ports": {}, "Networks": {"host": {}}}, "Mounts": []},
    ]
    write(base, "docker/containers.json", containers)
    write(base, "docker/volumes.json", [volume("booking-api-logs"), volume(WAHA + "_sessions", WAHA, "sessions"),
                                        volume(WAHA + "_media", WAHA, "media")])
    write(base, "docker/images.json", [
        {"Id": "sha256:1111111111111111111111111111111111111111111111111111111111111111",
         "RepoTags": ["ghcr.io/acme/booking-api:latest"],
         "RepoDigests": ["ghcr.io/acme/booking-api@sha256:" + "ab12" * 16]},
        {"Id": "sha256:2222222222222222222222222222222222222222222222222222222222222222", "RepoTags": [],
         "RepoDigests": ["devlikeapro/waha@sha256:41283bd89922ec3f722e5a772b844c451634d4aa72e9c34043c3480184f970fe"]}])
    write(base, "docker/du.json", {"/var/lib/docker/volumes/booking-api-logs/_data": 1840,
                                   "/var/lib/docker/volumes/%s_sessions/_data" % WAHA: 5120,
                                   "/var/lib/docker/volumes/%s_media/_data" % WAHA: 88000})
    write(base, "docker/compose-hash/%s.json" % WAHA, {"waha": "f01b5d5c8d3d7e50cec7ca5c1e93c73aafb4df48a56abea0138b3bb55c824333"})
    # What Dokploy wrote over the cloned file at deploy time: the yaml package re-serialised it
    # (comments gone) and added its labels.
    deployed = """services:
  waha:
    container_name: waha
    image: devlikeapro/waha:latest-2026.9.1@sha256:41283bd89922ec3f722e5a772b844c451634d4aa72e9c34043c3480184f970fe
    restart: always
    ports:
      - 33000:3000
    environment:
      - WHATSAPP_HOOK_URL=${WHATSAPP_HOOK_URL}
      - WHATSAPP_HOOK_CUSTOM_HEADERS=${WHATSAPP_HOOK_CUSTOM_HEADERS}
      - WAHA_API_KEY=${WAHA_API_KEY}
      - WAHA_DASHBOARD_NO_PASSWORD=true
      - WHATSAPP_SWAGGER_NO_PASSWORD=true
      - WHATSAPP_DEFAULT_ENGINE=NOWEB
      - WHATSAPP_RESTART_ALL_SESSIONS=true
      - WAHA_AUTO_START_DELAY_SECONDS=5
      - WAHA_RESTART_ALL_SESSIONS=true
      - WHATSAPP_HOOK_EVENTS=session.status
      - WHATSAPP_FILES_LIFETIME=0
      - WHATSAPP_FILES_FOLDER=/app/.media
    healthcheck:
      test:
        - CMD-SHELL
        - wget --spider -q http://localhost:3000 || exit 1
      interval: 5s
      timeout: 5s
      retries: 10
    volumes:
      - sessions:/app/.sessions
      - media:/app/.media
    networks:
      - dokploy-network
    labels:
      - dokploy.organization.id=org-fixture
      - dokploy.project.id=prj-booking
      - dokploy.project=Booking
      - dokploy.environment.id=env-booking-prod
      - dokploy.environment=production
      - dokploy.application.id=cmp-booking-waha
      - dokploy.application=booking-waha
      - dokploy.service=waha
volumes:
  sessions: null
  media: null
networks:
  dokploy-network:
    external: true
"""
    write(base, "fs" + files[0], deployed)
    write(base, "fs" + workdir + "/.env", "\n".join([
        'APP_NAME="%s"' % WAHA, 'COMPOSE_PROJECT_NAME="%s"' % WAHA,
        'WHATSAPP_HOOK_URL="http://booking-api-x7k2qd:8080/admin/whatsapp-webhook"',
        'WHATSAPP_HOOK_CUSTOM_HEADERS="%s"' % hook_headers,
        'WAHA_API_KEY="%s"' % secrets["Waha__ApiKey"], 'DOCKER_CONFIG="/root/.docker"']))
    # `docker compose config --format json --no-interpolate` of the deployed file, as Compose 5.5.1
    # prints it (environment and labels stay lists). The hash is what `config --hash '*'` printed.
    env_list = [l.strip()[2:] for l in deployed.splitlines() if l.strip().startswith("- W")]
    write(base, "docker/compose-config/%s.json" % WAHA, {
        "name": WAHA,
        "services": {"waha": {
            "container_name": "waha", "environment": env_list,
            "healthcheck": {"test": ["CMD-SHELL", "wget --spider -q http://localhost:3000 || exit 1"],
                            "timeout": "5s", "interval": "5s", "retries": 10},
            "image": waha_image,
            "labels": ["%s=%s" % kv for kv in waha_labels.items() if kv[0].startswith("dokploy.")],
            "networks": {"dokploy-network": None},
            "ports": [{"mode": "ingress", "target": 3000, "published": "33000", "protocol": "tcp"}],
            "restart": "always",
            "volumes": [{"type": "volume", "source": "sessions", "target": "/app/.sessions", "volume": {}},
                        {"type": "volume", "source": "media", "target": "/app/.media", "volume": {}}]}},
        "networks": {"dokploy-network": {"name": "dokploy-network", "external": True}},
        "volumes": {"sessions": {"name": WAHA + "_sessions"}, "media": {"name": WAHA + "_media"}},
    })
    write(base, "cloudflare/accounts__%s__cfd_tunnel__6f1c2b4a-8d3e-4f5a-9b7c-1e2d3f4a5b6c.json" % ACCOUNT, {
        "success": True, "result": {"id": "6f1c2b4a-8d3e-4f5a-9b7c-1e2d3f4a5b6c", "name": "booking-box",
                                    "config_src": "cloudflare", "status": "healthy"}})
    write(base, "cloudflare/accounts__%s__cfd_tunnel__6f1c2b4a-8d3e-4f5a-9b7c-1e2d3f4a5b6c__configurations.json" % ACCOUNT, {
        "success": True, "result": {"tunnel_id": "6f1c2b4a-8d3e-4f5a-9b7c-1e2d3f4a5b6c", "version": 7, "config": {"ingress": [
            {"hostname": "api.booking.example.com", "service": "http://localhost:5143", "originRequest": {}},
            {"hostname": "admin.otherproject.example", "service": "http://localhost:4000", "originRequest": {}},
            {"service": "http_status:404"}]}}})


# ---------------------------------------------------------------------------
# Shop: a git-built application, a Dokploy Postgres, shared variables


def shop():
    base = os.path.join(ROOT, "shop")
    shutil.rmtree(base, ignore_errors=True)
    P, E = "prj-shop", "env-shop-prod"
    WEB_ID, DB_ID, CF_ID = "app-shop-web", "pg-shop-db", "cmp-shop-tunnel"
    WEB, DB, CF = "shop-web-k2j4h1", "shop-db-x9y8z7", "shop-tunnel-q1w2e3"
    db_password = "fakeShopDbPassword7Kx2"
    project_row = {"projectId": P, "name": "Shop", "description": "Online shop", "createdAt": "2026-02-01T00:00:00.000Z",
                   "organizationId": "org-fixture", "env": "SENTRY_DSN=https://fakeSentryKey0123456789abcdef@o1.ingest.sentry.io/42\nLOG_LEVEL=info"}
    env_row = {"environmentId": E, "name": "production", "description": None, "createdAt": "2026-02-01T00:00:00.000Z",
               "env": "PUBLIC_URL=https://shop.example.com", "projectId": P, "isDefault": True}
    web_env = "\n".join([
        "DATABASE_URL=postgresql://shop:%s@%s:5432/shop" % (db_password, DB),
        "SENTRY_DSN=${{project.SENTRY_DSN}}",
        "LOG_LEVEL=${{project.LOG_LEVEL}}",
        "PUBLIC_URL=${{environment.PUBLIC_URL}}",
        "STRIPE_SECRET_KEY=fakeStripeSecretKey0123456789abcdefghij",
        "SESSION_SECRET=fake-session-secret-abcdef0123456789",
        "PORT=3000",
        "EMPTY_ONE=",
    ])
    resolved_web_env = [
        "DATABASE_URL=postgresql://shop:%s@%s:5432/shop" % (db_password, DB),
        "SENTRY_DSN=https://fakeSentryKey0123456789abcdef@o1.ingest.sentry.io/42",
        "LOG_LEVEL=info", "PUBLIC_URL=https://shop.example.com",
        "STRIPE_SECRET_KEY=fakeStripeSecretKey0123456789abcdefghij",
        "SESSION_SECRET=fake-session-secret-abcdef0123456789", "PORT=3000", "EMPTY_ONE=",
    ]
    cf_token = tunnel_token("0a0b0c0d-1111-2222-3333-444455556666")
    write(base, "api/settings.getDokployVersion.json", "v0.31.8")
    write(base, "api/settings.getWebServerSettings.json", {"id": "w", "serverIp": "10.0.0.9", "enableDockerCleanup": False})
    write(base, "api/project.all.json", [dict(project_row, environments=[
        {"environmentId": E, "name": "production", "isDefault": True,
         "applications": [{"applicationId": WEB_ID, "name": "web", "applicationStatus": "done"}],
         "compose": [{"composeId": CF_ID, "name": "tunnel", "composeStatus": "done"}],
         "postgres": [{"postgresId": DB_ID, "name": "db"}], "mysql": [], "mariadb": [], "mongo": [], "redis": [], "libsql": []},
        {"environmentId": "env-shop-staging", "name": "staging", "isDefault": False, "applications": [], "compose": [],
         "postgres": [], "mysql": [], "mariadb": [], "mongo": [], "redis": [], "libsql": []}], projectTags=[])])
    write(base, "api/environment.one__environmentId=%s.json" % E, dict(env_row, project=project_row))
    write(base, "api/application.one__applicationId=%s.json" % WEB_ID, {
        "applicationId": WEB_ID, "name": "web", "appName": WEB, "description": None, "env": web_env,
        "buildArgs": "NODE_ENV=production\nNPM_TOKEN=npm_fakeToken0123456789abcdef", "buildSecrets": None,
        "memoryLimit": "536870912", "cpuLimit": "1000000000", "memoryReservation": None, "cpuReservation": None,
        "command": None, "args": None, "sourceType": "github", "repository": "shop", "owner": "acme", "branch": "main",
        "buildPath": "/", "triggerType": "push", "autoDeploy": True, "username": None, "password": None,
        "dockerImage": None, "registryUrl": None, "buildType": "nixpacks", "dockerfile": None,
        "healthCheckSwarm": None, "replicas": 2, "applicationStatus": "done", "serverId": None, "environmentId": E,
        "networkIds": [], "detachDokployNetwork": False, "isPreviewDeploymentsActive": False,
        "environment": dict(env_row, project=project_row),
        "domains": [{"domainId": "dom1", "host": "shop.example.com", "https": True, "port": 3000, "path": "/",
                     "serviceName": None, "domainType": "application", "certificateType": "letsencrypt",
                     "internalPath": "/", "stripPath": False, "middlewares": [], "forwardAuthEnabled": False, "enabled": True}],
        "deployments": [],
        "mounts": [{"mountId": "m1", "type": "volume", "volumeName": "shop-uploads", "mountPath": "/app/uploads",
                    "serviceType": "application"},
                   {"mountId": "m2", "type": "file", "filePath": "config/app.json", "content": '{"feature": true}',
                    "mountPath": "/app/config/app.json", "serviceType": "application"},
                   {"mountId": "m3", "type": "bind", "hostPath": "/srv/shop/cache", "mountPath": "/app/cache",
                    "serviceType": "application"}],
        "redirects": [{"redirectId": "r1", "regex": "^https://www\\.shop\\.example\\.com/(.*)", "replacement": "https://shop.example.com/$1",
                       "permanent": True}],
        "security": [{"securityId": "s1", "username": "admin", "password": "fakeBasicAuthPw123"}],
        "ports": [], "registry": None, "buildRegistry": None, "server": None, "previewDeployments": [],
    })
    write(base, "api/postgres.one__postgresId=%s.json" % DB_ID, {
        "postgresId": DB_ID, "name": "db", "appName": DB, "databaseName": "shop", "databaseUser": "shop",
        "databasePassword": db_password, "description": None, "dockerImage": "postgres:17", "command": None, "args": None,
        "env": None, "externalPort": 5433, "applicationStatus": "done", "replicas": 1, "serverId": None, "environmentId": E,
        "environment": dict(env_row, project=project_row),
        "mounts": [{"mountId": "m4", "type": "volume", "volumeName": DB + "-data", "mountPath": "/var/lib/postgresql/data",
                    "serviceType": "postgres"}],
        "backups": [{"backupId": "b1", "appName": "backup-x", "schedule": "0 3 * * *", "enabled": True, "database": "shop",
                     "prefix": "shop-db", "destinationId": "dst-s3", "keepLatestCount": 7, "backupType": "database",
                     "databaseType": "postgres", "postgresId": DB_ID,
                     "destination": {"destinationId": "dst-s3", "name": "Backups", "bucket": "acme-backups"}}],
    })
    write(base, "api/compose.one__composeId=%s.json" % CF_ID, {
        "composeId": CF_ID, "name": "tunnel", "appName": CF, "env": "TUNNEL_TOKEN=" + cf_token, "sourceType": "raw",
        "composeType": "docker-compose", "composePath": "./docker-compose.yml", "suffix": "", "randomize": False,
        "isolatedDeployment": False, "createEnvFile": True, "command": "", "autoDeploy": False, "triggerType": "push",
        "composeStatus": "done", "serverId": None, "serviceNetworks": [], "watchPaths": [], "mounts": [], "domains": [],
        "backups": [], "deployments": [],
        "composeFile": "services:\n  cloudflared:\n    image: cloudflare/cloudflared:2025.9.1\n    restart: unless-stopped\n"
                       "    command: tunnel --no-autoupdate run\n    environment:\n      - TUNNEL_TOKEN=${TUNNEL_TOKEN}\n"
                       "    networks:\n      - dokploy-network\nnetworks:\n  dokploy-network:\n    external: true\n",
        "environment": dict(env_row, project=project_row),
    })
    for sid, kind in ((WEB_ID, "application"), (CF_ID, "compose")):
        write(base, "api/schedule.list__id=%s__scheduleType=%s.json" % (sid, kind), [])
        write(base, "api/volumeBackups.list__id=%s__volumeBackupType=%s.json" % (sid, kind), [])
    write(base, "api/volumeBackups.list__id=%s__volumeBackupType=postgres.json" % DB_ID, [])
    write(base, "api/destination.all.json", [
        {"destinationId": "dst-s3", "name": "Backups", "provider": "AWS", "accessKey": "fakeAwsAccessKeyAKIA0123",
         "secretAccessKey": "fakeAwsSecretKey0123456789abcdef0123456789", "bucket": "acme-backups", "region": "eu-west-1",
         "endpoint": "https://s3.eu-west-1.amazonaws.com", "additionalFlags": ["--s3-no-check-bucket"],
         "encryptionEnabled": False, "encryptionKey": None}])
    write(base, "api/registry.all.json", [])

    web_labels = dokploy_labels(P, "Shop", E, "production", WEB_ID, "web")
    db_labels = dokploy_labels(P, "Shop", E, "production", DB_ID, "db")
    web_svc = swarm_service("svc-shop-web", WEB, WEB + ":latest", resolved_web_env, web_labels,
                            mounts=[{"Type": "volume", "Source": "shop-uploads", "Target": "/app/uploads"},
                                    {"Type": "bind", "Source": "/etc/dokploy/applications/%s/files/config/app.json" % WEB,
                                     "Target": "/app/config/app.json"},
                                    {"Type": "bind", "Source": "/srv/shop/cache", "Target": "/app/cache"}],
                            replicas=2)
    web_svc["Spec"]["TaskTemplate"]["Resources"]["Limits"] = {"NanoCPUs": 1000000000, "MemoryBytes": 536870912}
    db_svc = swarm_service("svc-shop-db", DB, "postgres:17", ["POSTGRES_DB=shop", "POSTGRES_USER=shop",
                           "POSTGRES_PASSWORD=" + db_password], db_labels,
                           mounts=[{"Type": "volume", "Source": DB + "-data", "Target": "/var/lib/postgresql/data"}],
                           ports=[{"Protocol": "tcp", "TargetPort": 5432, "PublishedPort": 5433, "PublishMode": "host"}])
    write(base, "docker/info.json", INFO)
    write(base, "docker/networks.json", NETWORKS)
    write(base, "docker/services.json", DOKPLOY_SERVICES + [web_svc, db_svc])
    cf_dir = "/etc/dokploy/compose/%s/code" % CF
    write(base, "docker/containers.json", [
        task_container("c0ffee11web0000000000000000000000000000000000000000000000000011", WEB, 1, "sha256:4444", WEB + ":latest",
                       resolved_web_env, health=None),
        task_container("c0ffee12web0000000000000000000000000000000000000000000000000012", WEB, 2, "sha256:4444", WEB + ":latest",
                       resolved_web_env, health=None),
        task_container("c0ffee13db00000000000000000000000000000000000000000000000000013", DB, 1, "sha256:5555", "postgres:17",
                       ["POSTGRES_DB=shop", "POSTGRES_USER=shop", "POSTGRES_PASSWORD=" + db_password], health=None),
        compose_container("c0ffee14cfd0000000000000000000000000000000000000000000000000014", CF + "-cloudflared-1", CF,
                          "cloudflared", "cloudflare/cloudflared:2025.9.1", "sha256:6666", ["TUNNEL_TOKEN=" + cf_token],
                          cf_dir, [cf_dir + "/docker-compose.yml"], cf_dir + "/.env", "cfhash1", {},
                          networks={"dokploy-network": {"Aliases": ["cloudflared"], "DNSNames": ["cloudflared"]}},
                          cmd=["tunnel", "--no-autoupdate", "run"], restart="unless-stopped"),
    ])
    write(base, "docker/volumes.json", [volume("shop-uploads"), volume(DB + "-data")])
    write(base, "docker/images.json", [{"Id": "sha256:4444", "RepoTags": [WEB + ":latest"], "RepoDigests": []}])
    write(base, "docker/du.json", {"/var/lib/docker/volumes/%s-data/_data" % DB: 912000})
    write(base, "docker/compose-hash/%s.json" % CF, {"cloudflared": "cfhash1"})
    write(base, "docker/compose-config/%s.json" % CF, {
        "name": CF, "services": {"cloudflared": {"command": ["tunnel", "--no-autoupdate", "run"],
                                                 "environment": ["TUNNEL_TOKEN=${TUNNEL_TOKEN}"],
                                                 "image": "cloudflare/cloudflared:2025.9.1", "networks": {"dokploy-network": None},
                                                 "restart": "unless-stopped"}},
        "networks": {"dokploy-network": {"name": "dokploy-network", "external": True}}})
    write(base, "fs" + cf_dir + "/docker-compose.yml",
          "services:\n  cloudflared:\n    image: cloudflare/cloudflared:2025.9.1\n    restart: unless-stopped\n"
          "    command: tunnel --no-autoupdate run\n    environment:\n      - TUNNEL_TOKEN=${TUNNEL_TOKEN}\n"
          "    networks:\n      - dokploy-network\n    labels:\n      - dokploy.project=Shop\n"
          "networks:\n  dokploy-network:\n    external: true\n")
    write(base, "fs" + cf_dir + "/.env", 'APP_NAME="%s"\nCOMPOSE_PROJECT_NAME="%s"\nTUNNEL_TOKEN="%s"\nDOCKER_CONFIG="/root/.docker"\n'
          % (CF, CF, cf_token))
    write(base, "cloudflare/accounts__%s__cfd_tunnel__0a0b0c0d-1111-2222-3333-444455556666.json" % ACCOUNT,
          {"success": True, "result": {"id": "0a0b0c0d-1111-2222-3333-444455556666", "name": "shop-prod"}})
    write(base, "cloudflare/accounts__%s__cfd_tunnel__0a0b0c0d-1111-2222-3333-444455556666__configurations.json" % ACCOUNT,
          {"success": True, "result": {"config": {"ingress": [
              {"hostname": "shop.example.com", "service": "http://shop-web-k2j4h1:3000"},
              {"hostname": "db-admin.example.com", "service": "tcp://shop-db-x9y8z7:5432"},
              {"service": "http_status:404"}]}}})


def shop_split():
    """The shop project with its database on a remote Dokploy server: one fixture per host.

    shop-main is Dokploy's own host (web app and tunnel), shop-db the remote server
    (the Postgres service). The API answers are the same on both."""
    src = os.path.join(ROOT, "shop")
    DB, DB_ID = "shop-db-x9y8z7", "pg-shop-db"
    server = {"serverId": "srv-db1", "name": "DB box", "description": None, "ipAddress": "203.0.113.21", "port": 22,
              "username": "root", "appName": "server-db-box-abc123", "enableDockerCleanup": True,
              "createdAt": "2026-02-01T00:00:00.000Z", "organizationId": "org-fixture", "serverStatus": "active",
              "serverType": "deploy", "command": "", "sshKeyId": "ssh-1",
              "metricsConfig": {"server": {"type": "Remote", "port": 4500, "token": "fakeMetricsToken0123456789abc"}}}

    def load(base, rel):
        with open(os.path.join(base, rel), encoding="utf-8") as f:
            return json.load(f)

    for name, here in (("shop-main", lambda o: o != DB), ("shop-db", lambda o: o == DB)):
        base = os.path.join(ROOT, name)
        shutil.rmtree(base, ignore_errors=True)
        shutil.copytree(os.path.join(src, "api"), os.path.join(base, "api"))
        pg = load(base, "api/postgres.one__postgresId=%s.json" % DB_ID)
        pg.update(serverId=server["serverId"], server=server)
        write(base, "api/postgres.one__postgresId=%s.json" % DB_ID, pg)
        services = [x for x in load(src, "docker/services.json") if here(x["Spec"]["Name"])]
        if name == "shop-db":
            services = [x for x in services if x["Spec"]["Name"] == DB]
        write(base, "docker/services.json", services)
        write(base, "docker/containers.json", [c for c in load(src, "docker/containers.json")
                                               if here((c.get("Config") or {}).get("Labels", {}).get("com.docker.swarm.service.name"))])
        write(base, "docker/volumes.json", [v for v in load(src, "docker/volumes.json") if here(v["Name"][:-len("-data")] if v["Name"].endswith("-data") else v["Name"])])
        write(base, "docker/info.json", INFO)
        write(base, "docker/networks.json", NETWORKS)
        write(base, "docker/images.json", load(src, "docker/images.json") if name == "shop-main" else [])
        write(base, "docker/du.json", load(src, "docker/du.json") if name == "shop-db" else {})
        if name == "shop-main":
            for d in ("docker/compose-hash", "docker/compose-config", "fs", "cloudflare"):
                shutil.copytree(os.path.join(src, d), os.path.join(base, d))


if __name__ == "__main__":
    booking()
    shop()
    shop_split()
    print("wrote", ROOT)
