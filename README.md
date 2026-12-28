# Obstack installer

Install the Eagle console, Auth, Piper, Functions, EagleSRE and signed telemetry ingestion with the Python program `obstackctl`. Run the `./obstack` launcher from this directory. It selects the image policy, orchestrates the install and runs the acceptance test. Each installation owns a Kubernetes namespace, an Auth tenant and private Git repositories seeded from the packaged blueprints.

## Install published images

Use a linux/amd64 Kubernetes cluster with Traefik, network policies, a default writable storage class and cert-manager with a working ClusterIssuer. Configure three DNS records for the ingress address, for example `observe.example.org`, `git.observe.example.org` and `ingest.observe.example.org`. Reserve 87 GiB of logical persistent volumes for the bundled configuration. External PostgreSQL reduces the in-cluster allocation. Actual disk use depends on retention and traffic.

On a Linux workstation with Git, kubectl, curl, OpenSSL and Python 3.11+, clone the public installer. The launcher fetches Helm and Cosign and verifies the manifest against the bundled publisher key.

```sh
git clone https://github.com/nettersrl/obstack-installer.git
cd obstack-installer
cp examples/public.toml install.toml
# Set the cluster context, DNS name, issuer and administrator email in install.toml.
./obstack public install.toml --license-key-file /private/obstack-license-key
```

The publisher uses a pinned key and detached signatures without a public transparency log. Public mode verifies the signed release and component digests before installation. It stores the operator-supplied key in a namespace Secret mounted by the Eagle API. Each API pod uses its Kubernetes UID to acquire a signed Licman lease before listening. When an authenticated human uses Eagle, the API requests admission and reports a pseudonymous tenant/user identifier to Licman. Sessions and replicas sharing that identity consume one active-user seat. Idle browser tabs stop renewing the seat after five minutes. A disconnected replica's last reservation expires within 90 seconds. Licman rejects admissions above the purchased capacity. Each Bee node has its own activation. Public endpoint TLS uses the configured ClusterIssuer. Auth continues to authorize console and agent requests.

## Developer workstation

Use an x86-64 Linux host with single-node k3s, a working kubectl context, Traefik with its CRDs, a default storage class, network-policy enforcement, Docker with Buildx, Git, curl, OpenSSL, Python 3.11+, sudo access to local k3s, and the NSS utilities `certutil` and `pk12util`. The launcher installs Helm in the operator’s home if needed. The first compilation also downloads build dependencies. Source repositories are checked out beside the installer. Missing repositories are cloned from Codeberg using the developer's SSH identity.

```sh
./obstack local examples/local.toml
```

This command checks the cluster identity, builds all product images from committed source on this host, imports them into local k3s, creates workstation TLS credentials, installs the stack and submits signed telemetry. Local Eagle and Bee report `"licman": false` from their compiled binaries. The release manifest is in `~/.local/state/obstackctl-release/local.json`. The compiler cache and per-component build logs survive retries. The local image prefix is `localhost/obstack-dev`. Bee runs separately on a monitored host.

The local Vector pipeline flushes its telemetry sinks after 50 ms. The host agent waits for the receiver’s acknowledgement before sending the next queued batch. The shorter interval lets a single development node catch up after a cluster restart. The public profile uses a one-second interval.

The example uses the `default` kubectl context and the namespace `obstack-test`. Set `context`, `domain`, `namespace`, `email` and the Traefik HTTPS service `port` for another installation. The local setup maps the three installation hostnames to loopback and creates a separate Firefox profile.

```sh
cluster_uid=$(kubectl --context default get ns kube-system -o jsonpath='{.metadata.uid}')
state="$HOME/.local/state/obstackctl/$cluster_uid/obstack-test"
firefox --no-remote --profile "$state/browser" https://obstack.test:8843
# Print the generated recovery administrator password in your own terminal.
jq -r '.admin' "$state/credentials.json"
```

Sign in with the address configured in the TOML. The local ingress requires a client certificate for the console, Git and signed ingestion. The dedicated Firefox profile carries the client identity and the installation CA.

## Publish from your own host

The publisher requires Docker Buildx with the default Docker driver, Skopeo, Git source access and a Docker Hub credential with write access to `obstackit`. Authenticate the GitHub CLI (`gh`) with write access to `nettersrl/obstack-installer` for release publication. Authenticate with Docker's interactive prompt or password-stdin. The installer fetches the pinned Cosign tool if needed. Use the authorized signing identity from the publisher's private `~/.local/state/obstackctl-signing` directory. Back up this directory separately. Its public half must match `obstackctl/assets/publisher.pub`.

```sh
docker login --username obstackit
./obstack release
# Or keep this process running on the release workstation.
./obstack release --fetch --watch 300
```

A single run selects committed local main revisions. Watch mode fetches each origin/main and retries incomplete releases. It writes per-component logs in `~/.local/state/obstackctl-release/public`. The release builds the production Bee target with `BEE_LICENSE_FEATURE=licman` and Eagle with `EAGLE_LICENSE_FEATURE=licman`. The publisher runs both binaries to check their compiled features and requires both to refuse startup without licensing material. It pushes versioned images, checks anonymously fetched image manifests against the local builds, signs the digests with Cosign and verifies the signatures. The publisher then points Bee’s version tag and `latest` at its signed digest and verifies both by anonymous pull. The release descriptor binds component names, Git revisions and digests. The publisher commits the manifest and its signature together on GitHub main using the workstation's GitHub CLI session. A fresh clone receives the complete release. The watcher ignores commits that change only these two files.

The publisher can also run `./obstack package` to produce the wheel, standalone Linux CLI, Helm chart and signed checksums in `~/.local/share/obstackctl/release/current`.

## Deployment and verification

```sh
./obstack plan --config examples/local.toml
./obstack status --config examples/local.toml
./obstack verify --config examples/local.toml
```

The installer brings up storage and OpenBao, bootstraps Auth, configures separate Eagle and Piper service identities, deploys the applications, populates Forgejo, imports the packaged presets, starts the builder and waits for the published Vector revision. Auth provisions the tenant. Eagle and Piper each talk directly to Auth. Signed host batches pass through the gateway and the tenant-authenticated Vector receiver to telemetry storage. Eagle queries through Piper.

The verifier uses an approved test producer and a unique marker. It sends a trace, a metric and a log, reads them back through Eagle, and checks for a successful ingest-triggered function run and a matching SRE incident. It writes the IDs to `verification.json` in the operator state directory. Repeated verification creates new test data. API and browser checks, external PostgreSQL, host enrollment and recovery evidence are recorded in [the local trial](docs/local-trial.md).

## Operator state and recovery

Keep `~/.local/state/obstackctl/<cluster-uid>/<namespace>` private and backed up. It contains credentials, CA keys and OpenBao recovery material including its bootstrap root token. Rerun against the same namespace and state directory to resume an interrupted installation. A namespace already owned by another installation is refused.

For a **bundled installation on the same single-node k3s host**, the cold backup pauses workloads and copies every bound local-path PVC and operator state into encrypted archives. Allow a maintenance window and enough temporary disk space. After the copy it restores replica counts and unseals OpenBao. The backup command prints the separate recovery-key path.

```sh
archive="$HOME/backups/obstack-trial-02"
./obstack backup --config examples/local.toml --archive "$archive"
./obstack restore --config examples/local.toml --mode local \
  --release "$HOME/.local/state/obstackctl-release/local.json" \
  --namespace obstack-restored-02 --archive "$archive" \
  --key-file "$HOME/.local/state/obstackctl-recovery/$cluster_uid/obstack-test/obstack-trial-02.key"
```

Run `verify` before backup to capture the recovery acceptance IDs. Restore requires a new namespace, private operator state, the original application origin and empty volumes. Its ingress stays closed. Verification reaches the restored services via namespace-scoped port forwards. Use coordinated provider backups for external databases. The tested provider configuration takes a mode-0600 JSON file with four PostgreSQL URLs under the keys `auth`, `eagle`, `scripts` and `sre`. Each database and role must already exist and be reachable from the cluster.

```toml
[external.postgresql]
credentials_file = "pg-urls.json"
```

The application blueprints are under `obstackctl/assets/blueprints`. Host security history gets its own Piper namespace, `security`, in the `obstack_security` database with 400 days of retention, and a key that Auth accepts there only because it holds `security.read`. The installer creates one monitor per security event kind from `blueprints/security/monitors.json`, the same list the console offers as starting points, and maps them to the **Host security** service in EagleSRE. That service has no escalation policy: incidents open and nobody is paged until you assign one in EagleSRE **Services**. Every dashboard the console offers as a preset is created from `blueprints/dashboards.json`; a dashboard whose source is absent, such as MySQL on an installation without the MySQL receiver, shows no data until that telemetry arrives. Each install creates its own repository credentials, tenant IDs, trigger mappings and live pipeline publication. The proxy log detectors need a proxy access-log feed and ship as optional examples. Failing services and hosts short of processors or memory need no detector here: Eagle's built-in monitors cover them, and their incidents open on **Unassigned alerts** until you list them in a service. Bundled Forgejo, OpenBao, Valkey, SeaweedFS and GreptimeDB are part of the verified topology. This release targets fresh installs. See the trial report for the exact validation scope.

## Add a monitored host

Use a dedicated Linux x86-64 node with Docker, cgroup v2, a supported kernel (7.0 or newer for this Bee revision), a trusted SSH host key and sudo. Bee needs host-level kernel instrumentation privileges. The launcher checks the upstream Bee preflight and waits for readiness. This blueprint uses external capture and loopback-only OTLP. It starts a node-local Vector process, enrolls the Eagle Infra Agent using a one-use token and approves the fingerprint read via SSH. Bee sends traces through that Vector process, and its own metrics, capture state and observed call relationships through the agent's protected socket, so the built-in Bee monitors work on the node.

```sh
./obstack host install.toml ubuntu@monitor-01 \
  --node-license-key-file /private/bee-key-on-monitor-01
```

Everything the node sends belongs to the `production` environment, which the console shows first. Name another with `--environment staging`. The agent finds what runs on the node and collects its metrics, journal, inventory, containers and web server logs by itself. The host's **Collection** tab in Eagle lists what it found and does not collect, such as a Redis that you have not authorized or a MySQL that needs an account, with what each of them takes.

On a fresh node the launcher verifies and downloads the free Eagle Infra Agent package from its signed public Docker Hub image. Use `--agent-package /path/to/package.deb` to supply a local package. To publish an updated agent package from the release workstation, run `./obstack release-agent`, commit the generated package pin and run `./obstack release`. The publisher can also import the official package using `./obstack release-agent --package /path/to/package.deb`. The Bee license-key path is on the monitored node and is used only for initial activation. Public mode verifies and pulls the released Bee image by digest. Local mode uses `--mode local` and streams the workstation-built Bee image into the node's Docker daemon. The node must reach the console and ingest origins, including the workstation client-TLS bridge for the isolated local trial. The trial's VM connects through an SSH reverse tunnel to a private Unix socket. The workstation TLS key stays on the operator's machine.

## Blueprint provenance

| Reference repository inspected | Reusable installation asset |
|---|---|
| `translated/obstack-deployment` | Component roles and deployment ordering inform the chart and bootstrap. Installation origin, namespace, credentials and service identities are derived for each deployment. |
| `translated/obstack-pipeline` | The pipeline repository is seeded at installation and receives revisions from the active Eagle instance. Tenant and trigger identities come from its APIs. |
| `translated/obstack-staging-functions` | Function sources are packaged as templates. The installer creates its own environment and reconciles each deployed trigger with its EagleSRE service. |

The monitored host launcher and preflight are from Obstack Bee commit `78dec2cf4daf`. The built-in Functions pack carries its declared Eagle SDK/runtime identity. Installing a published release requires no access to the three reference repositories.
