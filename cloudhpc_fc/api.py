# SPDX-License-Identifier: GPL-3.0-or-later
# cloudHPC add-on for FreeCAD - access to the cloudHPC API v2
#
# All API work is done by the cloudHPC Python SDK (https://pypi.org/project/cloudhpc/,
# MIT). An installed SDK (pip install -U cloudhpc) is used when it is at least MIN_SDK,
# otherwise the copy bundled in _vendor/: the add-on never needs pip.
# This module only adapts the SDK to what the panel needs.

import os

MIN_SDK = (0, 1, 0)


def _version_tuple(v):
    out = []
    for part in str(v).split("."):
        num = "".join(ch for ch in part if ch.isdigit())
        if not num:
            break
        out.append(int(num))
    return tuple(out)


try:
    import cloudhpc as sdk  # installed copy, if recent enough
    if _version_tuple(getattr(sdk, "__version__", "0")) < MIN_SDK:
        raise ImportError
    SDK_SOURCE = "installed"
except ImportError:
    from ._vendor import cloudhpc as sdk  # bundled copy
    SDK_SOURCE = "bundled"

from . import __version__ as _ADDON_VERSION  # noqa: E402

SDK_VERSION = sdk.__version__
APP = f"cloudHPC-FreeCAD/{_ADDON_VERSION}"   # User-Agent prefix, seen in the server logs

SIGNUP_URL = "https://cloudhpc.cloud/form-request/"
PROFILE_URL = "https://cloud.cfdfeaservice.it/"
DOCS_URL = "https://docs.cloudhpc.cloud/"

UPLOAD_NAME = "upload.tar.gz"
LINK_WAIT = 60          # seconds to wait for a download link (storage index can be slow)

STATUS = {
    10: "Completed",
    20: "Pending",
    30: "Running",
    40: "Stopping",
    50: "Stopped",
    60: "Error",
}
ACTIVE_STATUS = (20, 30, 40)

# every SDK error derives from CloudHPCError; APIError is the name the panel uses
APIError = sdk.CloudHPCError


def apikey_file():
    """API key saved by cloudHPCexec / the SDK (~/.cfscloudhpc/apikey), if any."""
    try:
        with open(os.path.join(os.path.expanduser("~"), ".cfscloudhpc", "apikey"),
                  encoding="utf-8") as f:
            return f.readline().strip() or None
    except OSError:
        return None


def simulation_page(sim_id):
    return CloudHPC("").client.simulation_page(int(sim_id))


class CloudHPC:
    """The panel's view of the API: a thin layer over cloudhpc.Client.

    The key typed in the panel is the only one used (from_env=False): the add-on
    never picks up CLOUDHPC_API_KEY or the apikey file by itself. The server can
    still be changed with CLOUDHPC_API_URL / CLOUDHPC_BASEURL (e.g. staging)."""

    def __init__(self, apikey):
        self.client = sdk.Client(api_key=(apikey or "").strip(), from_env=False, app=APP)

    # options -----------------------------------------------------------------
    def cpu_options(self):
        return self.client.cpu_options()

    def ram_options(self):
        return self.client.ram_options()

    def script_options(self):
        return self.client.scripts()

    # storage -----------------------------------------------------------------
    def upload(self, local_path, folder, filename=UPLOAD_NAME, progress=None):
        """Upload local_path to folder/filename (signed URL, streamed PUT, then the
        storage index is refreshed)."""
        return self.client.storage.upload_file(local_path, folder, filename, progress=progress)

    def results(self, folder):
        """Result archives (*.tar.gz) of a storage folder, largest first. The SDK
        already leaves out upload.tar.gz and CloudHPC-massive-files-*."""
        return [it for it in self.client.storage.results(folder)
                if it.basename.endswith(".tar.gz")]

    def download(self, item, dest, progress=None):
        """Download a storage item (or path) to the local file dest."""
        return self.client.storage.download(item, dest, progress=progress, wait=LINK_WAIT)

    # simulations -------------------------------------------------------------
    def add_simulation(self, cpu, ram, script, folder, regular=False):
        return self.client.simulations.launch(cpu=int(cpu), ram=ram, script=script,
                                              folder=folder, regular=regular)

    def simulation(self, sim_id):
        """Status code of a simulation (10 completed, 20 pending, ...)."""
        return self.client.simulations.get(int(sim_id)).status_code

    def stop(self, sim_id, soft=True):
        # the panel shows Stop only for active runs: no extra status call
        return self.client.simulations.stop(int(sim_id), soft=soft, check=False)
