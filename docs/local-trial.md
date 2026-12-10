# Local installation trial

The trial runs on a single linux/amd64 k3s node, version v1.37.3+k3s1, using Traefik, Kubernetes network policies and local-path storage. The node advertises 16 CPUs and 78 GiB allocatable memory. The bundled profile requests ten PVCs totaling 87 GiB. These describe the test machine and requested volumes, not a production sizing requirement.

| Check | Observed result |
|---|---|
| Bundled install | In `obstack-test`, Eagle returned the signed trace `9dcb5d5d098c009b57e50973a7baec58` and the matching metric and log. The ingest-triggered run `ab159b62-31e7-42ad-aee5-0277518d99a8` succeeded. The metric trigger produced incident `5a39b571-3d9e-4b72-8c87-5263eb3ea170`. |
| Independent install | `obstack-repeat` used external PostgreSQL in a separate provider namespace. It returned trace `b67224312ccb243ee0e96fcbeee07bf8`, run `e375173f-9a3e-464b-b458-54ac6ea0c203` and incident `063b0dc0-1251-42a5-a831-088a24bff297`. |
| Authorization and network isolation | Both installs rejected unsigned uploads and credentials from the other installation. The Functions runtime reached its broker. Attempts to connect directly from the runtime to Auth, Valkey and OpenBao were denied. |
| Console | Firefox signed in using the dedicated CA/client identity. Its session survived a full refresh on the logs page, with certificate validation enabled. |
| Recovery | A cold encrypted backup of `obstack-test` restored into new PVCs in `obstack-restored`. Through that namespace's APIs the verifier retrieved the original tenant, successful run, trace and incident. The primary returned to service. |
| Real host enrollment | A disposable Ubuntu 26.04 VM, x86-64 kernel 7.0.0-43-generic, enrolled its actual Eagle Infra Agent. Auth approved the fingerprint reported over SSH and issued a Bee producer credential. |

Eagle's public API image at `sha256:4198885128437161f3178190fa83959810d56bfd438cf088e5113c8fd745a464` reported `licman=true` and refused to start with a missing installation token. Docker Hub served the image anonymously and Cosign verified its signature with the installer publisher key. The local Eagle binary reported `licman=false`.
