# Read a logical OS run

Use `matrix-system run-status RUN_ID` in the system environment. Both existing
entry points keep their original binding. The command uses one GET and never
submits, retries, redirects or runs an installer. Set MATRIX_OS_STATUS_URL to
an operator-approved HTTPS collection URL and MATRIX_OS_STATUS_TOKEN to a
dedicated read credential only after a compatible endpoint is deployed.
Neither has a default. Unset both to disable the read.

The proposed status endpoint appends the logical ID to the configured path.
It receives X-Matrix-Status-Versions with 2.0,1.0. Every response includes the
matching run_id and schema_version. A 1.0 status describes a worker only.
A 2.0 response supplies stage from the OS run envelope and worker_status
separately. Verification requires a reported status, and a matching run_id
and SHA-256 reference for pass or fail. This client reports the server's view.
It cannot verify an artifact or grant execution authority.

Exit 0 requires completed OS and worker stages and a reported pass. Exit 1
covers pending, failed and unknown outcomes. Exit 2 means no usable response.
Optional --release decodes catalog_item through the LM-018 SDK when installed.
A catalog badge cannot establish that a run passed.

Run `python -m pytest -q tests/unit/test_config.py tests/unit/test_lm_run_status.py`
with dev dependencies. The paired job pins both the OS schema and SDK fixture
and uses a mock HTTP transport. It makes no production requests.
