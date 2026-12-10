# Minecraft Create server

This deployment provides a second Minecraft server running **All of Create 1.21.1** on NeoForge.

Paper and Create use separate workloads and storage volumes. Only one server may run at a time, while both share the existing Playit agent, public tunnel, and player-facing address.

## Current GitOps mode

The staging overlays declare Create as the active server:

| Workload            | Desired replicas |
| ------------------- | ---------------: |
| Paper StatefulSet   |                0 |
| Paper Alloy logger  |                0 |
| Create StatefulSet  |                1 |
| Create Alloy logger |                1 |
| Shared Playit agent |                1 |

`Service/minecraft-active` currently points to:

`minecraft-create.minecraft-create.svc.cluster.local`

## Deployment details

| Item                              | Value                          |
| --------------------------------- | ------------------------------ |
| Namespace                         | `minecraft-create`             |
| StatefulSet                       | `minecraft-create`             |
| Container image                   | `itzg/minecraft-server:java21` |
| Modpack platform                  | `AUTO_CURSEFORGE`              |
| CurseForge slug                   | `aoc`                          |
| Manifest file                     | `8609966`                      |
| Mod loader                        | NeoForge for Minecraft 1.21.1  |
| Initial heap                      | 4 GiB                          |
| Maximum heap                      | 6 GiB                          |
| Pod CPU request                   | 2 cores                        |
| Pod memory request                | 8 GiB                          |
| Pod memory limit                  | 9 GiB                          |
| Persistent storage                | `/srv/minecraft-create/data`   |
| PV/PVC capacity                   | 90 GiB                         |
| Minecraft metrics host port       | `9941`                         |
| Network/storage metrics host port | `9102`                         |

The deployment uses CurseForge client manifest file `8609966` rather than server-pack file `8609968`. `AUTO_CURSEFORGE` uses the client manifest to resolve the declared mod loader and mod collection.

The NeoForge Prometheus Exporter is installed through CurseForge file `5657655`.

## Shared Playit tunnel

Paper and Create share the existing public Playit tunnel so players retain the same public address and saved favorite.

The existing Playit tunnel is configured with:

* Local address: `minecraft-active.minecraft.svc.cluster.local`
* Local port: `25565`

`Service/minecraft-active` is an `ExternalName` alias controlled through GitOps.

Create mode uses:

`minecraft-create.minecraft-create.svc.cluster.local`

Paper mode uses:

`minecraft.minecraft.svc.cluster.local`

The Playit agent, Secret, public allocation, and tunnel are not recreated or scaled during a server switch.

## Secrets

Create has its own namespace-scoped Secret:

`minecraft-create/minecraft-create-private`

Its SOPS-encrypted manifest is:

`apps/staging/minecraft-create/minecraft-private.sops.yaml`

The Secret was cloned from the existing Paper configuration and safely updated using the age identity held by Lovelace.

The deployed Secret contains four keys:

* `OPS`
* `RCON_PASSWORD`
* `SEED`
* `WHITELIST`

`CF_API_KEY` is not currently stored in this Secret.

The Flux `apps` Kustomization decrypts the file using `Secret/flux-system/sops-age`. No plaintext values are stored in Git.

Create does not have a separate Playit Secret.

## Storage

Create uses a dedicated 100 GiB ext4 volume mounted at:

`/srv/minecraft-create`

The Kubernetes local PersistentVolume exposes:

`/srv/minecraft-create/data`

The PersistentVolume advertises 90 GiB and is pinned to `k8s-worker-01`.

The Minecraft Create StatefulSet is also explicitly pinned to `k8s-worker-01` using `kubernetes.io/hostname`, matching the PersistentVolume node affinity and making the storage dependency explicit in both the workload and storage manifests.

The data directory uses UID/GID `1000:1000` with mode `2775`, matching the Minecraft container and existing Paper storage.

The PersistentVolume uses the `Retain` reclaim policy. Both the PersistentVolume and PersistentVolumeClaim are protected from Flux pruning.

The StorageClass uses `WaitForFirstConsumer`. While Create is dormant, the PVC may remain `Pending` and the PV `Available`. When Create is activated, scheduling the pod binds the claim to the retained local volume.

## Mutual-exclusion safeguards

Create has required pod anti-affinity against Paper:

* Label: `app=minecraft`
* Namespace: `minecraft`
* Topology: `kubernetes.io/hostname`

Paper has the reciprocal required pod anti-affinity against Create:

* Label: `app=minecraft-create`
* Namespace: `minecraft-create`
* Topology: `kubernetes.io/hostname`

These rules prevent both servers from scheduling concurrently on `k8s-worker-01`, even if replica counts are accidentally configured incorrectly.

Replica counts and the `minecraft-active` alias must still be changed together through GitOps.

## Switching to Create

The Create-mode GitOps change declares the following state:

1. Scale the Paper StatefulSet and Paper Alloy logger to zero.
2. Retain the shared Playit agent at one replica.
3. Apply Paper’s reciprocal anti-affinity guard.
4. Redirect `Service/minecraft-active` to the Create service.
5. Scale the Create StatefulSet and Create Alloy logger to one.

A temporary offline period is expected while Paper shuts down and the modpack downloads and initializes.

Do not use live `kubectl scale` commands against these Flux-managed workloads.

## Switching back to Paper

The reverse GitOps change must:

1. Scale the Create StatefulSet and Create Alloy logger to zero.
2. Redirect `Service/minecraft-active` to the Paper service.
3. Scale the Paper StatefulSet and Paper Alloy logger to one.
4. Keep the shared Playit agent running.

The public Playit address remains unchanged in both modes.

## Connectivity proxy compatibility

### Incident: 2026-12-10

Connectivity 7.6, bundled with the All of Create modpack, provides
malformed traffic detection and source-IP blocking.

All public connections forwarded through Playit appear to Minecraft
as connections from the Playit pod IP. Blocking that shared address
therefore makes the public Minecraft endpoint unavailable to all users.

Confirmed historical blocking events:

| Date | Local time | Blocked address |
| --- | --- | --- |
| 2026-10-24 | 21:39:23 | 10.42.0.5 |
| 2026-12-08 | 18:54:53 | 10.42.0.10 |
| 2026-12-09 | 08:37:23 | 10.42.0.128 |
| 2026-12-10 | 04:58:23 | 10.42.0.142 |

The December 10 investigation verified:

- Playit remained running with zero container restarts.
- Kubernetes DNS and Service routing were functional.
- Direct Minecraft protocol requests from Lovelace succeeded.
- Requests originating from the Playit network namespace failed.
- Packet captures confirmed TCP forwarding to Minecraft.
- Connectivity explicitly logged blocking the current Playit pod IP.

Earlier Playit API HTTP 502 and 522 errors were also observed, but
their causal relationship to this incident was not established.

All recorded blocking events align with the public monitoring
request cadence. Monitoring is a suspected contributor, not a
confirmed original trigger.

### Configuration policy

Disable only Connectivity's malformed traffic detector:

    /data/config/connectivity.json
    .malformedtraffic.enabled = false

The remaining Connectivity features and the installed mod version
are preserved.

This is a deliberate security exception for the shared proxy
architecture. Minecraft online authentication and player whitelist
enforcement must remain enabled.

The exception removes application-level malformed traffic protection.
Authentication and whitelisting do not replace that protection.

The configuration resides on the persistent Create data volume.
It is not automatically reconciled by Flux. Revalidate this policy
after modpack upgrades, configuration regeneration or storage recovery.

Do not whitelist the entire Kubernetes pod CIDR or introduce
periodic Playit restarts to work around this issue.

### Remediation and rollback

The version-specific operational script is:

`operations/minecraft/connectivity-remediation.sh`

It supports three modes:

- `inspect`: validate and display the audited configuration.
- `apply`: preserve the original and disable the detector.
- `rollback`: restore the audited original configuration.

The backup is stored at:

`/data/maintenance-backups/connectivity-20261210/connectivity.json.original`

The script validates checksums and JSON structure, preserves file
ownership and permissions, and uses same-directory atomic replacement
for both the configuration and its original backup.

Repeated application validates the complete expected configuration
before reporting success. Unexpected configuration drift causes the
operation to fail closed.

Run only one remediation operation at a time. Do not concurrently
edit the Connectivity configuration through another session.

Inspection mode may be executed inside the Create Minecraft container
through an authorized Kubernetes administrative session.

For apply and rollback, prefer cold maintenance on k8s-worker-01
to avoid concurrent writes by Minecraft or its mods.

### Cold maintenance procedure

1. Verify the worker storage mount and available capacity.
2. Verify the remediation script against its audited SHA-256.
3. Adapt only the CONFIG, MOD and BACKUP_DIR paths from /data/
   to /srv/minecraft-create/data/.
4. Confirm zero connected players and record the workload baseline.
5. Suspend the flux-system and apps Kustomizations.
6. Execute an acknowledged RCON save-all flush.
7. Scale the Create StatefulSet to zero and wait for pod deletion.
8. Verify that no minecraft-create-0 runtime containers remain.
9. Confirm that remaining observability workloads do not mount
   the Minecraft persistent data.
10. Create and verify a complete cold backup outside the PVC directory.
11. Execute the checksum-verified offline script in apply or rollback mode.
12. Verify configuration semantics, checksums, ownership and permissions.
13. Merge the reviewed GitOps configuration revision change.
14. Resume Flux reconciliation and restore the declared replica count.
15. Perform functional acceptance without restarting Playit.

The temporary Flux suspension is an operational maintenance exception.
Infrastructure and monitoring Kustomizations remain active.
Do not leave either suspended Kustomization paused after maintenance.

The worker requires jq, GNU tar, sha256sum and standard filesystem
utilities. The December 10 maintenance installed Debian's jq package
version 1.7.1-6+deb13u4 without upgrading other packages.

The configuration backup does not replace a world backup.

### Maintenance execution record: 2026-12-10

The remediation script passed all 14 isolated execution tests,
including exact rollback, idempotency, configuration drift rejection,
modified JAR rejection and corrupted backup rejection.

The production server acknowledged save-all flush. Persisted shutdown
logs confirmed all dimensions were saved, Distant Horizons database
connections were closed and mod I/O workers stopped.

Pod termination took approximately 301 seconds. The application-level
save and shutdown sequence completed earlier. The remaining termination
delay is unresolved and should be investigated separately.

Alloy remained operational and had no Minecraft persistent data mount.

A complete uncompressed cold backup was created at:

    /srv/minecraft-create/backups/2026-12-10-connectivity/

The backup contains:

- minecraft-create-data.tar
- SHA256SUMS
- archive-inventory.txt

The archive is approximately 10 GiB and contains 5,664 entries.
GNU tar comparison against the stopped production source reported
no differences. All three Distant Horizons SQLite databases were
verified in the archive inventory.

The archive and its verification files are root-owned with mode 0600.
The backup directory is root-owned with mode 0700.

Archive SHA-256:

    ca0671f20a78bdd6d594e98f2d7bf324a0cd895b4bbc443ab01628a899ad8298

Original configuration SHA-256:

    6b95731807c56659d67f5c439439493834d0c42ad33baf23ef60d45bb7e73202

Remediated configuration SHA-256:

    4aee901f9111859bf9d5f870f08e5de2c9707c1d18c0e67ef0d69e2fd0b29ee0

Unchanged Connectivity 7.6 JAR SHA-256:

    2366973ddae5ba00b9ba15a26e5b610a6648038b9f2549bf81b9ae61342b281a

Repository remediation script SHA-256:

    2b99bbf8574ac74fa001a3d2dda9867dbb0bd6f2308d8b614cc591e3bd1cb94a

Offline path-adapted script SHA-256:

    f17f2656886688c027f0511081524092d8b79825e639281161265bdc2aa07d27

Production configuration remediation passed at approximately
14:15 EST on December 10, 2026.

The resulting configuration matched the isolated test fingerprint.
Only malformedtraffic.enabled changed. The original configuration
backup and mod JAR passed checksum verification. Both configuration
files retained numeric ownership 1000:1000 and permissions 0664.

Online authentication, player whitelisting and enforced whitelist
settings remained unchanged.

The full backup resides on the same physical filesystem as production.
It is a maintenance rollback checkpoint, not off-node disaster recovery.
A full restoration test was not performed.

### Production acceptance: 2026-12-10

Remediation PR #159 was merged into authoritative Forgejo main.

- Remediation commit: 86692da1fb61aa232e0bbe10545c03ed7b72c4f1
- Deployment revision: b7d35dd6d643ac25b8f10907fffca9755a3bee51

Both temporarily suspended Flux Kustomizations were resumed.
All five Kustomizations reported Ready=True and Suspended=False
at the deployment revision.

The Create StatefulSet returned to its declared replica count of one.
All four Minecraft pod containers became ready with zero restarts.

Minecraft completed application startup at 14:24:01 EST.

#### Configuration persistence

Post-start verification confirmed:

- The remediated configuration retained its expected SHA-256.
- Connectivity malformed traffic detection remained disabled.
- No unrelated configuration values changed.
- The original configuration backup remained intact.
- The Connectivity 7.6 JAR retained its original checksum.
- Configuration ownership and permissions remained 1000:1000 and 0664.
- Online authentication and whitelist enforcement remained enabled.

The CurseForge and NeoForge startup lifecycle did not overwrite
the remediated configuration.

#### Protocol acceptance

All five Minecraft Java Edition status protocol tests passed.

| Source | Destination | Result | Response time |
| --- | --- | --- | --- |
| Lovelace | Minecraft pod | Pass | 10.2 ms |
| Lovelace | Minecraft ClusterIP | Pass | 4.7 ms |
| Playit network namespace | Minecraft pod | Pass | 4.5 ms |
| Playit network namespace | Minecraft ClusterIP | Pass | 4.2 ms |
| Lovelace | Public Playit endpoint | Pass | 640.3 ms |

Each test returned a valid Minecraft 1.21.1 status response
using protocol version 767.

The measured response times are individual acceptance measurements,
not sustained latency benchmarks or service-level objectives.

#### Proxy identity preservation

The existing Playit process remained running throughout maintenance.

| Property | Preserved value |
| --- | --- |
| Pod | playit-5b6474fd69-hjsr4 |
| Pod UID | 59b779e1-2c64-4e7b-929d-2ad6692bc65f |
| Pod IP | 10.42.0.142 |
| Runtime PID | 643409 |
| Container restart count | 0 |

The Minecraft backend pod IP changed from 10.42.1.205 to 10.42.1.3
as expected following StatefulSet recreation.

The original Playit source address successfully completed both
direct backend and ClusterIP status requests after remediation.

No Playit restart, image downgrade, firewall modification or
periodic restart workaround was required.

#### Monitoring and authenticated login

The central Prometheus MinecraftPublicEndpointDown rule reported:

- State: inactive
- Health: ok
- Last error: null
- Active alerts: none
- Last evaluation: 2026-12-10T19:25:37.586827747Z

An authorized player successfully authenticated and joined at
14:28:09 EST through the unchanged Playit source IP, 10.42.0.142.

RCON independently confirmed one connected player.

No new malformed traffic blocking messages were found in the
inspected post-start log interval.

#### Acceptance disposition

Immediate functional production acceptance passed.

The investigation confirmed that Connectivity blocked the shared
Playit source address. Service recovery without restarting Playit
supports this diagnosis.

Restarting Minecraft also cleared its in-memory blocking state.
Immediate recovery therefore does not independently establish the
long-term effectiveness of disabling malformed traffic detection.

The original malformed traffic trigger remains unconfirmed.

### Stability observation

Status: pending.

Observation window:

- Start: 2026-12-10 14:28 EST
- Earliest completion: 2026-12-13 14:28 EST
- Duration: 72 hours

Review public endpoint monitoring history, Connectivity logs,
Playit restart history and persistent configuration integrity.

Distinguish unrelated availability incidents from recurrence of
the Connectivity shared-source blocking mechanism.

Do not mark stability acceptance complete until the observation
window has elapsed and its evidence has been reviewed.

### Outstanding follow-up work

- Rotate Playit credentials exposed during incident diagnostics.
- Audit public monitoring handshake compatibility.
- Evaluate alternative pre-authentication traffic protection.
- Establish automated off-node Minecraft backups.
- Investigate the prolonged Kubernetes pod termination delay.
- Record independently verified SSH worker host trust in the
  NovaLabs security documentation.

Retain the verified cold maintenance backup until its retention
disposition has been explicitly reviewed.

Rollback requires restoring the original configuration before a
second controlled restart. Reverting the Git commit alone does not
restore PVC-resident configuration.

### Acceptance criteria

- Connectivity malformed traffic detection is disabled.
- Other configuration values remain unchanged.
- Original configuration backup passes checksum verification.
- Minecraft online authentication and whitelist enforcement remain enabled.
- Direct backend and ClusterIP protocol checks succeed.
- Protocol checks from the Playit network namespace succeed.
- Public Minecraft status queries succeed.
- An authorized player can connect.
- The existing Playit pod remains unchanged during recovery.
- No recurrence is observed during the subsequent 72-hour observation period.

Acceptance results must be recorded after deployment.

## Validation

Validate the Paper overlay:

`kubectl kustomize .\apps\staging\minecraft`

Validate the Create overlay:

`kubectl kustomize .\apps\staging\minecraft-create`

Validate the complete Flux application tree:

`flux build kustomization apps --path .\apps\staging`

Check repository formatting:

`git diff --check`

## References

* [itzg AUTO_CURSEFORGE documentation](https://docker-minecraft-server.readthedocs.io/en/latest/types-and-platforms/mod-platforms/auto-curseforge/)
* [All of Create manifest file 8609966](https://www.curseforge.com/minecraft/modpacks/aoc/files/8609966)
* [Prometheus Exporter file 5657655](https://www.curseforge.com/minecraft/mc-mods/prometheus-exporter/files/5657655)
