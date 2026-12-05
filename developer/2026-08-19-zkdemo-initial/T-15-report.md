# T-15 · Verify sample.env

- Reviewed the fully commented sample against US-01. It lists the six supported settings, the first-file lookup order, source precedence, built-in defaults, global flag positions, the advertised endpoint contract, and the required server endpoint.
- Ran the installed CLI in two temporary working directories with a separate empty home directory. One working directory had no configuration file and the other had an unchanged copy of `sample.env` as `.env`. Both listed the same real ZooKeeper instance, rendered and updated the endpoint file, and produced identical missing-option diagnostics for cluster, name, file, and endpoint.
- Observed the built-in bootstrap target `127.0.0.1:2181`, the 10.0-second connection timeout, and the 0–3.0-second update delay range in both runs. A subprocess-only loopback relay routed the bootstrap request to disposable ZooKeeper 3.10.0 because a separate project uses the host's default port.
