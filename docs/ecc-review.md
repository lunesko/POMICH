# ECC integration review

PR #117 pins upstream ECC 2.2.3 but also links rules and skills into discovery paths and registers an MCP launcher that imports upstream JavaScript. A pinned commit controls the version. It does not establish trust in hooks, instructions, or a server with access to the working directory.

Run `bash scripts/ecc-review.sh` manually to fetch a verified revision into a new private temporary directory. Inspect its archive with `tar -tf` and `tar -xOf`. No checkout, hooks, MCP server, automatic discovery or runtime dependency is required. Remove the temporary directory after review.

For an update, review upstream changes including licenses, network access, file writes and subprocesses before updating the pin. Enable only individually reviewed files in a separate change. Never load secrets into the review environment.
