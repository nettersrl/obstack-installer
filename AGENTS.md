# obstack-installer

## Obstack installer

This repository owns the Python CLI, launcher, Helm chart, packaged blueprints and signed release descriptor. Update the README and the relevant example when the operator procedure changes.

From this checkout, run `./obstack local examples/local.toml` on the single-node k3s development host. The launcher builds committed component sources, imports the images into k3s and checks signed ingestion and readback. The local Eagle and Bee binaries have licensing disabled at compile time.

For a new public installation, set the Kubernetes context, namespace, DNS name, issuer and administrator email in a copy of `examples/public.toml`. Run `./obstack public install.toml --license-key-file /private/eagle-key`. This verifies the signed image digests and installs the Licman-enabled Eagle build. Public Bee requires its own node activation. Use `./obstack status --config install.toml` and `./obstack verify --config install.toml` against the same operator state.

On the authorized release workstation, `./obstack release --fetch` publishes once and `./obstack release --fetch --watch 300` checks for new main revisions every five minutes. The workstation builds and signs the images and publishes the signed manifest. Keep signing keys, license values and operator state in protected storage.

The existing Translated staging installation uses the site runbook in the Eagle checkout at `deploy/kubernetes/staging/README.md`. Its proxy, OpenBao, storage, Swarm hosts and operator state belong to that installation.
