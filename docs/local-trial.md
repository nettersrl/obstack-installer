# Local installation trial

The trial runs on a single linux/amd64 k3s node, version v1.37.3+k3s1, using Traefik, Kubernetes network policies and local-path storage. The node advertises 16 CPUs and 78 GiB allocatable memory. The bundled profile requests ten PVCs totaling 87 GiB. These describe the test machine and requested volumes, not a production sizing requirement.

## Rust 1.100.1 release, 10 December 2026

Both the local and public linux/amd64 image sets were built on the release workstation. The Rust compiler marker in the shipped Eagle API, Auth, Piper, EagleSRE, builder, gateway and Bee binaries matched `rustc 1.100.1 (20ddd0171 2026-11-25)`. The Ubuntu Infra Agent package `0.1.0-31` was installed and ran on the disposable VM. Bee’s kernel bytecode uses its separate Rust nightly toolchain.

An anonymous installer checkout verified the descriptor and all 11 component signatures. Bee’s Docker Hub tags `latest` and `0.3.0` resolved to the same signed digest. Public Eagle and Bee both refused startup without licensing material. A disposable Licman server and the official SDK verified cross-replica user deduplication, capacity denial, logout and seat expiry. These tests used synthetic entitlements. The catalog listed Eagle at €3.49 per active user per month.

Running `./obstack local examples/local.toml` updated the existing installation. Eagle returned the signed trace `cd563632ac79d2c4220292e78f22fb00`, its log and metric. The Functions run was `e1c97300-a31b-493e-a3f0-a4773de7845b` and the SRE incident was `035fef62-c5c1-4b76-89da-1251b42be3cb`.

Bee on the Ubuntu VM captured a request to `/obstack-http-1c142d40bce5453c`. Eagle returned trace `caab3dcf7b4e409eeebf8a494da02034` when queried for that path, the enrolled host ID and the Bee producer. The first readback attempt timed out with older batches still in the agent’s queue. With the local Vector sink interval set to 50 ms, the agent delivered 100 queued batches in a measured 20-second interval and the original request became visible.

## Earlier installation trials

| Check | Observed result |
|---|---|
| Bundled install | In `obstack-test`, Eagle returned the signed trace `9dcb5d5d098c009b57e50973a7baec58` and the matching metric and log. The ingest-triggered run `ab159b62-31e7-42ad-aee5-0277518d99a8` succeeded. The metric trigger produced incident `5a39b571-3d9e-4b72-8c87-5263eb3ea170`. |
| Independent install | `obstack-repeat` used external PostgreSQL in a separate provider namespace. It returned trace `b67224312ccb243ee0e96fcbeee07bf8`, run `e375173f-9a3e-464b-b458-54ac6ea0c203` and incident `063b0dc0-1251-42a5-a831-088a24bff297`. |
| Authorization and network isolation | Both installs rejected unsigned uploads and credentials from the other installation. The Functions runtime reached its broker. Attempts to connect directly from the runtime to Auth, Valkey and OpenBao were denied. |
| Console | Firefox signed in using the dedicated CA/client identity. Its session survived a full refresh on the logs page, with certificate validation enabled. |
| Recovery | A cold encrypted backup of `obstack-test` restored into new PVCs in `obstack-restored`. Through that namespace's APIs the verifier retrieved the original tenant, successful run, trace and incident. The primary returned to service. |
| Real host enrollment | A disposable Ubuntu 26.04 VM, x86-64 kernel 7.0.0-43-generic, enrolled its actual Eagle Infra Agent. Auth approved the fingerprint reported over SSH and issued a Bee producer credential. |

Eagle's public API image at `sha256:4198885128437161f3178190fa83959810d56bfd438cf088e5113c8fd745a464` reported `licman=true` and refused to start with a missing installation token. Docker Hub served the image anonymously and Cosign verified its signature with the installer publisher key. The local Eagle binary reported `licman=false`.

The compiled local release was applied to `obstack-test`. Its signed verification returned trace `59f7b9b46a1ab36603792af63719ea2d`, run `a2ac6f97-0acc-4be5-967a-7e81a2d2782d` and incident `14bd302b-e764-4201-924d-589013b9367f`. On the Ubuntu VM, the local Bee binary passed readiness and captured an HTTP request to `/obstack-http-5ff350226f864a75`. Eagle returned trace `420363bbf55f84022c068f3a27af1e98` for that path, the VM's enrolled host identity and the Bee producer. The node used loopback Vector and the signing Infra Agent. During the simultaneous control-plane rollout, the agent reported one permanently rejected batch. This trial establishes delivery of the marked request, not lossless rolling upgrades.

The released Eagle binary also contacted Netter Licman with an invalid activation and refused startup after Licman denied it. Public end-to-end startup with a customer entitlement requires a valid activation for that installation.

A single run of the developer command created a fresh installation in the empty namespace `obstack-accept` with warm build caches. Its three signed signals were visible through Eagle. The trace ID was `7dc15fab45bdb226c10d8d20357c18dc`, the successful Functions run was `d9de61f4-c575-4cf7-baa0-9c594f068bd1`, and the SRE incident was `fb2605fd-6d47-44c2-929e-0562e6247c3e`. A separate encrypted-backup restore into `obstack-recovery-check` recovered the original linked records.

Four namespace metric samples during a 15-second primary verification window peaked at 151 mCPU and 1,118 MiB. The ten primary volumes occupied about 203 MiB on the host filesystem at measurement time. These short observations describe this trial only. The local offline image archive contained 21 images and occupied 1,533,360,884 bytes. Import into a separate containerd namespace reproduced all 21 locked digests.
