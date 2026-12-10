# Renovate

## Purpose

Renovate automates dependency discovery and opens update pull requests against the primary Forgejo repository.

It runs inside Lovelace as an hourly CronJob in the `renovate` namespace.

## Platform configuration

The intended configuration is:

| Setting | Value |
| --- | --- |
| Platform | `forgejo` |
| Endpoint | `https://forgejo.caliconet.lab/api/v1/` |
| Repository | `NovaLabs/lovelace-cluster` |
| Author | `Lovelace Renovate Bot <renovate-bot@caliconet.lab>` |
| Schedule | Hourly |
| Concurrency policy | `Forbid` |

The API token is loaded from the SOPS-encrypted `renovate-container-env` Secret. Do not store the token in the ConfigMap, CronJob, or `renovate.json`.

## Forgejo HTTPS certificate trust

Renovate communicates with Forgejo through its API and uses Git subprocesses for repository operations. These clients must trust the internal Caddy certificate authority.

The verified public root certificate is stored at `infrastructure/controllers/base/renovate/forgejo-caddy-root-ca.crt` and distributed through the `forgejo-caddy-root-ca` ConfigMap in the `renovate` namespace.

The CronJob mounts the certificate read-only at `/etc/forgejo-ca/ca.crt` and configures:

- `NODE_EXTRA_CA_CERTS` to add the Caddy root to Node.js certificate trust.
- `RENOVATE_CUSTOM_ENV_VARIABLES`, configured in `renovate-configmap`, explicitly forwards the Forgejo-specific `GIT_CONFIG_*` certificate settings to Git subprocesses. Renovate otherwise filters these variables from its child-process environment.

This preserves the default public CA trust used for GitHub and external dependency registries. TLS verification must remain enabled.

The expected Caddy root certificate SHA-256 fingerprint is:

`A52BBC297D0802299900451B120ABAC6423533B18112B51958A05DB812A5A321`

If the Caddy root CA changes, verify the replacement certificate's fingerprint, update both GitOps copies, and reconcile the affected CronJobs through Flux. The replacement Jobs must be tested against Forgejo HTTPS. Never commit Caddy's private CA key.

### Forgejo OCI registry

The desired Forgejo OCI registry endpoint is
`https://forgejo.caliconet.lab` through Caddy.

The Forgejo API also uses HTTPS through the same reverse proxy.

Renovate retains its existing Node.js and Git subprocess CA trust
configuration. The legacy `insecureRegistry` host rule is removed
from the desired configuration.

The registry advertises its standard Docker V2 Bearer authentication
challenge with an HTTPS token endpoint.

If private image lookups require additional authentication, configure
registry-specific read credentials using a SOPS-encrypted Secret.
Do not store credentials in the ConfigMap.

Validate scheduled Renovate operation, repository access and Docker
datasource lookups after Flux reconciles the transport changes.

The legacy Forgejo HTTP publication remains temporarily available
during migration. Do not retire it until all identified consumers
have passed acceptance.

## Repository configuration

The root `renovate.json` enables Kubernetes YAML discovery. Renovate inspects applicable manifests and proposes image-tag updates as pull requests.

### Renovate container image lifecycle

Effective December 9, 2026, Renovate is an intentional exception
to the cluster's version-pinned container image policy.

The CronJob manifest at
`infrastructure/controllers/base/renovate/cronjob.yaml`
uses the following configuration:

```yaml
image: renovate/renovate:latest
imagePullPolicy: Always
```

Each new CronJob container resolves the current image digest
against the upstream registry. Existing cached image layers
can be reused, while missing layers are downloaded as needed.

The repository configuration explicitly excludes this image
from Renovate dependency update pull requests. All other
eligible dependencies remain under normal Renovate management.

Flux continues to manage the declarative CronJob configuration,
but the runtime image version is resolved independently of Git.

#### Image retention

The previous version-pinning policy was introduced to mitigate
container image storage growth.

Following the November 17, 2026 garbage collection changes,
unused image retention is managed by the node-level policy
described in [Operations](operations.md#k3s-image-garbage-collection).

Garbage collection does not guarantee immediate removal of
superseded images.

#### Operational trade-offs

- Runtime image versions can change without a Git commit.
- Container startup depends on upstream registry availability.
- Upstream breaking changes may disrupt scheduled Renovate runs.
- Exact deployment reproducibility is not guaranteed.

#### Rollback

If an upstream release causes a regression, identify a known
working image version or digest and explicitly pin it in the
CronJob manifest through the normal Forgejo/Flux workflow.

Prefer digest pinning for deterministic rollback and use
`imagePullPolicy: IfNotPresent` for the pinned image.

The repository package exclusion remains active during rollback
to prevent automated updates from overriding the temporary pin.

Validate the next Renovate Job and inspect its logs before
restoring the automatic image refresh policy.

### Flux installation update policy

The root `renovate.json` disables the **Kubernetes manager** for
`clusters/staging/flux-system/gotk-components.yaml`. This prevents
independent updates of controller image tags without their matching CRDs.
The **Flux manager** remains enabled to propose coordinated `fluxcd/flux2`
release updates. Do not disable it merely because it opens a Flux upgrade
PR; review these PRs under the [Flux system upgrade procedure](gitops-workflow.md#flux-system-upgrades).

The `fluxcd/flux2` release version is a **bundle version**, not a single
runtime image tag. Renovate regenerates `gotk-components.yaml`; Flux then
applies that desired state after the PR is merged. No Flux controller
images should be individually upgraded through Renovate's Kubernetes manager.

### Rebase/retry requests

For an out-of-date Renovate PR, check the **rebase/retry** box in its PR
description. This is a request, not an immediate Git operation: the hourly
Renovate CronJob processes it and may force-push a refreshed commit. After
that run, fetch the PR branch, confirm it is current with `main`, and
revalidate its final revision before merging. Do not confuse Forgejo's
**Update branch** action with the actual **Merge pull request** operation.

## Trigger a manual run

Create a one-off Job from the CronJob:

```bash
kubectl create job \
  --from=cronjob/renovate \
  renovate-manual-$(date +%s) \
  -n renovate
```

Watch it:

```bash
kubectl get jobs,pods -n renovate
kubectl logs -n renovate job/<job-name> --follow
```

Remove the completed manual Job after inspection if desired.

## Verify deployed configuration

```bash
kubectl get configmap renovate-configmap \
  -n renovate \
  -o jsonpath='{.data.RENOVATE_PLATFORM}{"\n"}{.data.RENOVATE_ENDPOINT}{"\n"}{.data.RENOVATE_GIT_AUTHOR}{"\n"}'
```

```bash
kubectl get cronjob renovate \
  -n renovate \
  -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[0].args}{"\n"}'
```

## Forgejo permissions

The Renovate bot needs enough repository access to:

- Read repository content and metadata
- Create and update branches
- Create and update pull requests
- Create related issues or comments when Renovate requires them

Use the narrowest Forgejo token permissions that satisfy those operations.

## Mirror caveat

Renovate must operate against Forgejo, not GitHub. GitHub is a mirror. Branches and pull requests created only on GitHub can be removed or closed when Forgejo mirrors its authoritative refs.

## Troubleshooting

If no PR appears:

1. Confirm the CronJob produced a Job.
2. Inspect the Job log for authentication, endpoint, or repository errors.
3. Confirm `RENOVATE_PLATFORM=forgejo`.
4. Confirm the endpoint includes `/api/v1/`.
5. Confirm the repository argument uses the Forgejo owner and repository name.
6. Confirm the encrypted token belongs to the Renovate bot and is not expired.
7. Confirm the bot can push a test branch and open a PR in Forgejo.