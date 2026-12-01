# Radio

## Purpose

The Radio application provides one continuous online station from the Lovelace cluster. All listeners hear the same Icecast source. Music selection and encoding are handled by Liquidsoap, while Icecast serves the stream.

The infrastructure is GitOps-managed in this repository. The audio library is managed separately in the Forgejo `NovaLabs/radio-library` repository using Git LFS.

Public stream:

```text
https://radio.caliconet.ca/radio.mp3
```

Internal stream:

```text
https://lovelace-radio.caliconet.lab/radio.mp3
```

Both ingress objects expose the exact `/radio.mp3` path. The public ingress does not expose the Icecast admin path.

## Architecture

```mermaid
flowchart TD
    operator["Library operator"] -->|add / remove / rename audio| library["Forgejo<br/>NovaLabs/radio-library"]
    library -->|Git + Git LFS| sync["radio-library-sync CronJob<br/>every 5 minutes"]

    image["Forgejo OCI registry<br/>digest-pinned sync image"] --> sync
    deploykey["radio-library-ssh<br/>read-only deploy key"] --> sync
    pullsecret["radio-registry-auth<br/>read-only package token"] --> sync

    sync --> repo["/srv/radio/music/repo"]
    repo --> validate["LFS fsck + release validation"]
    validate --> releases["/srv/radio/music/releases/<commit>"]
    releases --> current["/srv/radio/music/current"]
    current --> liquidsoap["Liquidsoap<br/>playlist reload = 60s"]
    liquidsoap -->|192 kbps MP3| icecast["Icecast :8000"]
    icecast --> traefik["Traefik"]
    traefik --> public["Public /radio.mp3"]
    traefik --> private["Internal /radio.mp3"]
```

## Kubernetes resources

The radio resources are under:

```text
apps/base/radio/
apps/staging/radio/
images/radio-library-sync/
monitoring/configs/staging/radio/
```

Important objects:

| Object | Purpose |
| --- | --- |
| Namespace `radio` | Application boundary |
| Deployment `liquidsoap` | Playlist, encoding, Icecast source |
| ConfigMap `liquidsoap-config` | Liquidsoap program |
| Deployment `icecast` | Stream server |
| Service `icecast` | Cluster-local port 8000 |
| PVC/PV `radio-music` | Persistent radio filesystem |
| CronJob `radio-library-sync` | Content reconciliation every five minutes |
| Secret `icecast-auth` | Source, relay, and admin credentials |
| Secret `radio-library-ssh` | Read-only Forgejo deploy key and known-hosts data |
| Secret `radio-registry-auth` | Read-only Forgejo OCI registry credential |
| Secret `radio-tls-secret` | Internal TLS material |
| Certificate `radio-public` | cert-manager production certificate for the public stream |
| Ingress `radio-stream` | Internal exact-path stream |
| Ingress `radio-public-stream` | Public exact-path stream |

All Secret manifests committed to this public repository must remain SOPS-encrypted.

## Placement

Radio intentionally spans both scheduling models used by Lovelace.

Storage-bound workloads are pinned directly to `k8s-worker-01`:

- `Deployment/liquidsoap`
- `CronJob/radio-library-sync`

Both depend on the `radio-music` local PersistentVolume at `/srv/radio/music`, whose node affinity also targets `k8s-worker-01`.

The stateless `Deployment/icecast` uses the logical core pool instead:

```text
novalabs.io/node-pool=core
```

This keeps the storage dependency explicit while allowing stateless radio components to follow the cluster's logical scheduling model.

## Playback configuration

Liquidsoap currently:

- reads `/music/current/music`
- selects tracks randomly
- reloads the playlist every 60 seconds
- wraps the playlist in `mksafe`
- encodes MP3 at 192 kbps
- publishes to Icecast at `/radio.mp3`

The stable `current` path is important. Library synchronization never modifies the directory Liquidsoap is actively reading in place.

## Radio library repository

The content repository is:

```text
NovaLabs/radio-library
```

Current layout:

```text
radio-library/
├── music/       # Normal rotation
├── idents/      # Station IDs / bumpers; reserved for later scheduling logic
├── specials/    # Special programming; reserved for later scheduling logic
└── .gitattributes
```

Audio files are stored through Git LFS rather than normal Git blobs. The repository tracks the common station audio formats with LFS.

### Routine library management

From an existing checkout of `radio-library`:

```bash
git switch main
git pull --ff-only origin main

# Add, remove, or rename files under music/.
# Use normal filesystem tools or the file manager.

git add .
git status
git commit -m "library: update music rotation"
git push
```

The sync CronJob follows only `origin/main`. A push to another branch does not change the live station until that change reaches `main`.

For added audio, verify that Git LFS sees the files:

```bash
git lfs ls-files
```

Do not manually copy new music into `/srv/radio/music/current`. Git is the source of truth for the library.

## What happens after a push

```mermaid
sequenceDiagram
    participant O as Operator
    participant F as Forgejo
    participant C as Sync CronJob
    participant R as repo/
    participant N as releases/new
    participant P as current
    participant L as Liquidsoap

    O->>F: git push main
    C->>C: Acquire filesystem flock
    C->>F: Fetch origin/main
    C->>R: Reset checkout to target commit
    C->>R: git lfs pull
    C->>R: git lfs fsck
    C->>N: Copy music / idents / specials
    C->>N: Validate tracked file count
    C->>P: Atomic symlink replacement
    L->>P: Playlist reload
    C->>C: Keep current + previous release
    C->>R: git lfs prune
```

If the library commit has not changed, the fast path exits with:

```text
Library already current at <commit>
```

No audio is recopied.

## Atomic release model

Host filesystem:

```text
/srv/radio/music/
├── repo/
│   ├── .git/
│   │   └── lfs/
│   └── music/
├── releases/
│   ├── <previous-commit>/
│   │   └── music/
│   └── <current-commit>/
│       └── music/
├── current -> releases/<current-commit>
└── .radio-library-sync.lock
```

The reconciler:

1. locks the entire shared radio filesystem with `flock`
2. fetches the desired library commit
3. materializes and verifies Git LFS content
4. copies a complete temporary release
5. confirms the tracked and published music-file counts match
6. atomically replaces `current`
7. keeps the current and immediately previous release
8. prunes older release directories and unneeded LFS objects

`concurrencyPolicy: Forbid` prevents normal CronJob overlap. The filesystem lock additionally protects against a manually-created Job racing a scheduled Job.

## Checking sync status

Show the CronJob:

```bash
kubectl -n radio get cronjob radio-library-sync
```

Show recent Jobs:

```bash
kubectl -n radio get jobs --sort-by=.metadata.creationTimestamp
```

Show the newest sync Job:

```bash
JOB=$(kubectl -n radio get jobs \
  -l app=radio-library-sync \
  --sort-by=.metadata.creationTimestamp \
  -o jsonpath='{.items[-1].metadata.name}')

echo "$JOB"
kubectl -n radio logs "job/$JOB"
```

Normal unchanged-library output is short:

```text
Acquired radio library reconciliation lock.
From ssh://forgejo.caliconet.lab:2222/NovaLabs/radio-library
 * branch            main       -> FETCH_HEAD
Library already current at <commit>
```

A changed library additionally reports the target commit, Git LFS validation, tracked/published counts, and the new `current` target.

### Forgejo HTTPS certificate trust

The `radio-library-sync` CronJob fetches the radio library through SSH, but Git LFS retrieves its large audio objects through Forgejo HTTPS.

Forgejo uses Caddy's internal certificate authority. The verified public root certificate is stored at `apps/base/radio/forgejo-caddy-root-ca.crt` and distributed through the namespace-scoped `forgejo-caddy-root-ca` ConfigMap.

The CronJob mounts the certificate read-only at `/etc/forgejo-ca/ca.crt`. Git's `GIT_CONFIG_*` environment variables configure URL-scoped CA trust for `https://forgejo.caliconet.lab/`, including Git LFS requests. TLS certificate verification remains enabled.

The verified Caddy root certificate has SHA-256 fingerprint:

`A52BBC297D0802299900451B120ABAC6423533B18112B51958A05DB812A5A321`

If Caddy's internal root CA is rotated, verify the replacement certificate's fingerprint, update the public CA file, and deploy the change through Flux. New reconciliation Jobs will receive the updated ConfigMap. Never commit Caddy's private CA key.

## Force a reconciliation

Normally, wait for the five-minute schedule. For an immediate test:

```bash
JOB="radio-library-sync-manual-$(date +%s)"

kubectl -n radio create job \
  --from=cronjob/radio-library-sync \
  "$JOB"

kubectl -n radio logs -f "job/$JOB"
```

A manual Job may start at the same time as a scheduled Job. This is safe: the filesystem lock allows one reconciler to proceed while the other exits cleanly.

Delete a one-off test Job afterward if desired:

```bash
kubectl -n radio delete job "$JOB" --ignore-not-found
```

## Verify the published library

Filesystem checks must be run on `k8s-worker-01`, because the local PV exists there.

```bash
readlink /srv/radio/music/current
ls -1 /srv/radio/music/releases
find /srv/radio/music/current/music -type f | wc -l
df -h /srv/radio
```

Expected behavior:

- `current` points to `releases/<full-commit-sha>`
- the current release contains the desired track count
- normally two release directories exist after at least two successful library versions: current and previous

Do not run cluster `kubectl` commands from the worker unless kubeconfig is explicitly configured there. Use `lovelace` for normal Kubernetes and Flux commands.

## Verify Liquidsoap

Check that the Deployment is healthy:

```bash
kubectl -n radio get pods -l app=liquidsoap
```

When a rollout has recently occurred, avoid `kubectl logs deployment/liquidsoap` if more than one pod still exists, because Kubernetes may select an older pod. Select the newest pod explicitly:

```bash
NEWPOD=$(kubectl -n radio get pods \
  -l app=liquidsoap \
  --sort-by=.metadata.creationTimestamp \
  -o jsonpath='{.items[-1].metadata.name}')

kubectl -n radio logs "$NEWPOD" --since=10m |
grep -E 'Initial load|Reloading playlist|Prepared|current'
```

The active configuration should reference:

```text
/music/current/music
```

A normal library update should not restart Liquidsoap. The pod name/start time should remain stable and its restart count should remain unchanged.

## Deleted tracks and the Liquidsoap queue

Liquidsoap may already have queued a filename from the previous library when `current` switches to a new release.

If that track was deleted, a one-time message such as this can appear:

```text
Nonexistent file or ill-formed URI "/music/current/music/<deleted-track>"
```

That is not a station restart. The old filename was queued before the atomic switch. `mksafe` allows the source to continue, and the next playlist reload uses the new library.

## Rollback

The normal rollback mechanism is Git, not manual filesystem manipulation.

Revert the bad content commit in `radio-library` and push the revert to `main`:

```bash
git switch main
git pull --ff-only origin main
git revert <bad-library-commit>
git push
```

The CronJob sees the new commit, creates a validated release from the reverted tree, and atomically publishes it.

The immediately previous physical release is retained as operational insurance, but a manual symlink rollback will be overwritten by the next reconciliation because Forgejo `main` remains the desired state. Use a Git revert for durable rollback.

## Storage and recovery

The radio PV:

- requests 60 GiB
- uses the `radio-local` StorageClass
- maps to `/srv/radio/music`
- has node affinity for `k8s-worker-01`
- uses `persistentVolumeReclaimPolicy: Retain`
- has Flux prune protection on the persistent resources

The physical filesystem is node-local and non-portable. PV retention is not a backup.

Useful checks on the worker:

```bash
df -h /srv/radio
du -sh /srv/radio/music/repo
du -sh /srv/radio/music/releases/*
```

The persistent repository is intentionally larger than the live music tree because it contains both the Git working tree and the Git LFS object cache. Published releases consume additional space.

## Secrets

| Secret | Minimum privilege / purpose |
| --- | --- |
| `icecast-auth` | Icecast source, relay, and admin credentials |
| `radio-library-ssh` | Read-only SSH deploy key for `NovaLabs/radio-library` |
| `radio-registry-auth` | Read-only Forgejo package/OCI credential |
| `radio-tls-secret` | Internal TLS material |

Never commit plaintext versions of these files.

To encrypt a new or replaced radio Secret using the staging SOPS policy:

```powershell
sops `
  --config .\clusters\staging\.sops.yaml `
  --encrypt `
  --in-place `
  .\apps\staging\radio\<secret>.sops.yaml
```

Verify the secret value is visibly `ENC[...]` and a `sops:` metadata block exists before staging it.

## Library sync container image

Source:

```text
images/radio-library-sync/
├── Dockerfile
└── sync.sh
```

The image contains Git, Git LFS, OpenSSH, `flock`, and the reconciliation script. The CronJob therefore starts directly into reconciliation instead of downloading and installing packages every five minutes.

The workload is pinned by digest rather than a mutable tag.

### Rebuild and publish a new sync image

Build from the image directory on a Docker-capable host:

```bash
docker build \
  -t forgejo.caliconet.lab/novalabs/lovelace-cluster/radio-library-sync:<version> \
  .
```

Run a basic entrypoint test with an empty temporary library:

```bash
TESTDIR=$(mktemp -d)

docker run --rm \
  -v "$TESTDIR:/library" \
  forgejo.caliconet.lab/novalabs/lovelace-cluster/radio-library-sync:<version>

rm -rf "$TESTDIR"
```

The expected failure is:

```text
Acquired radio library reconciliation lock.
ERROR: /library/repo is not a valid Git checkout
```

That confirms the entrypoint, shell line endings, and `flock` work.

Authenticate to Forgejo using a separate package **read/write** token. Do not place the token directly on the command line:

```bash
read -rsp "Forgejo token: " FORGEJO_TOKEN
echo

printf '%s' "$FORGEJO_TOKEN" |
  docker login forgejo.caliconet.lab \
    --username <forgejo-user> \
    --password-stdin

unset FORGEJO_TOKEN
```

Push:

```bash
docker push \
  forgejo.caliconet.lab/novalabs/lovelace-cluster/radio-library-sync:<version>
```

Record the returned `sha256:` digest, then update `apps/staging/radio/library-sync-cronjob.yaml` to the new digest through the normal pull-request workflow.

After publishing, log out if the build host does not need persistent registry credentials:

```bash
docker logout forgejo.caliconet.lab
```

The package-write credential used for publishing should be separate from the package-read credential used by Kubernetes.

## Forgejo registry transport configuration

The desired OCI registry endpoint is `https://forgejo.caliconet.lab`
through the centralized DockerLXC Caddy reverse proxy.

Git repository operations continue to use SSH on TCP 2222.
Git LFS object transfers use HTTPS through Caddy with the existing
URL-scoped Git certificate trust configuration.

These are independent transport and authentication layers.

### Docker build host

On Linux Docker Engine build hosts, install the verified public
DockerLXC Caddy root certificate at:

    /etc/docker/certs.d/forgejo.caliconet.lab/ca.crt

Verify its SHA-256 fingerprint against the documented Forgejo HTTPS
trust anchor before installation.

Other Docker platforms must configure the equivalent trusted registry
CA using their supported certificate management procedure.

Use the registry hostname without an explicit port in image tags,
Docker login commands and image publishing commands.

Do not disable TLS verification or configure the replacement HTTPS
registry as insecure.

Retain the existing HTTP registry exception during migration until
authenticated HTTPS publishing is validated. Remove that exception
during final legacy transport cleanup.

### k3s worker

The radio synchronization workload is scheduled on k8s-worker-01.
The worker uses registry-specific CA trust without modifying the
system-wide certificate trust store.

The verified public CA is installed at:

    /etc/rancher/k3s/certs/forgejo-caddy-root-ca.crt

The transitional configuration in `/etc/rancher/k3s/registries.yaml`
is:

    mirrors:
      "forgejo.caliconet.lab:3002":
        endpoint:
          - "http://forgejo.caliconet.lab:3002"

    configs:
      "forgejo.caliconet.lab":
        tls:
          ca_file: /etc/rancher/k3s/certs/forgejo-caddy-root-ca.crt

Back up the existing configuration before editing it.

Activate configuration changes by restarting only the affected
K3s agent:

    sudo systemctl restart k3s-agent

Verify node readiness, container runtime health, generated
containerd registry configuration and workload continuity.

The November 30, 2026 migration baseline confirmed that the worker
agent restart preserved all nine existing non-Job Pods, their
container identities and restart counters.

The control-plane node was not restarted.

Containerd transport and Kubernetes registry authentication remain
separate concerns:

- `registries.yaml` configures trusted registry transport.
- `radio-registry-auth` supplies package-read authentication.
- The existing image digest remains unchanged.
- The SOPS-encrypted Secret temporarily retains credentials for
  both registry hostnames.

Remove the legacy HTTP mirror and authentication entry after
HTTPS image retrieval and scheduled workload acceptance.

A successful Job using a cached image does not independently
establish successful registry access. Verify authenticated image
retrieval through HTTPS before retiring the old endpoint.

An unchanged music library takes the reconciliation fast path
and does not exercise Git LFS object downloads.

## Public TLS and ingress

The public stream uses a cert-manager `Certificate` issued by the production Let's Encrypt `ClusterIssuer`.

Public ingress:

```text
radio.caliconet.ca
exact path: /radio.mp3
```

Internal ingress:

```text
lovelace-radio.caliconet.lab
exact path: /radio.mp3
```

Because both paths are exact, adding a public stream ingress does not automatically publish `/admin/` or the rest of the Icecast interface.

## Troubleshooting quick reference

### CronJob does not run

```bash
kubectl -n radio get cronjob radio-library-sync
kubectl -n radio get jobs --sort-by=.metadata.creationTimestamp
```

Confirm `SUSPEND` is `False`.

### ImagePullBackOff

Check Pod events:

```bash
kubectl -n radio describe pod <pod-name>
```

Common causes:

- worker missing `/etc/rancher/k3s/registries.yaml`
- registry transport attempting HTTPS instead of HTTP
- missing/invalid `radio-registry-auth`
- package token no longer has read access

### Library sync exits immediately

If another reconciliation already holds the lock, the expected message is:

```text
Radio library reconciliation already in progress; exiting.
```

This is a successful safety path, not an error.

### Release validation failed

Inspect the Job logs. The reconciler deliberately refuses promotion if the Git-tracked music count and prepared release count differ.

The existing `current` release remains in service when validation fails.

### Stream is running but library seems old

Check on `k8s-worker-01`:

```bash
readlink /srv/radio/music/current
```

Then compare that commit with the latest `radio-library` `main` commit and check the newest sync Job logs.

### Liquidsoap is healthy but one removed track errors once

This can happen when the filename was queued before the atomic release switch. Confirm the pod did not restart and wait for the next playlist reload.

## Planned extensions

The current library-management and publication path is complete. Future radio work can layer on top of it without changing the content deployment contract:

- richer Liquidsoap scheduling and crossfades
- station IDs and weighted pools
- live-DJ override
- dedicated radio metrics and Grafana dashboard
- internal-only Icecast administration ingress
- automated CI build/publish for `radio-library-sync`
