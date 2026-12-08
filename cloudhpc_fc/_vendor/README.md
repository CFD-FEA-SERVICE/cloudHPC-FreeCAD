# Bundled packages

| Package | Version | Source | License |
|---|---|---|---|
| `cloudhpc` (cloudHPC Python SDK) | 0.1.0 | https://pypi.org/project/cloudhpc/ — https://github.com/CFD-FEA-SERVICE/cloudHPC-pythonSDK (commit 938d851) | MIT (`cloudhpc/LICENSE`) |

The copy is unmodified (taken from the PyPI wheel `cloudhpc-0.1.0-py3-none-any.whl`).
`cloudhpc_fc/api.py` uses an installed `cloudhpc` (e.g. `pip install -U cloudhpc`)
when it is at least this version, otherwise this bundled copy.

To update: replace `cloudhpc/` with the `cloudhpc/` folder of the new wheel and
update the version in this table and in `MIN_SDK` in `api.py`.
