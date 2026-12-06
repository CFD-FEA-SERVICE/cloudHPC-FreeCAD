# SPDX-License-Identifier: GPL-3.0-or-later
# cloudHPC add-on for FreeCAD - REST client for the cloudHPC API v2
#
# Same calls as the official cloudHPCexec client
# (https://github.com/CFD-FEA-SERVICE/CloudHPC/tree/master/exampleAPI).
# Standard library only (urllib): FreeCAD's Python does not always ship "requests".

import json
import os
import time
import urllib.error
import urllib.request

DEFAULT_BASEURL = "cloud.cfdfeaservice.it"
SIGNUP_URL = "https://cloudhpc.cloud/form-request/"
PROFILE_URL = "https://cloud.cfdfeaservice.it/"
DOCS_URL = "https://docs.cloudhpc.cloud/"

UPLOAD_NAME = "upload.tar.gz"
UPLOAD_CONTENT_TYPE = "application/octet-stream"
TIMEOUT = 60             # seconds for normal API calls
TRANSFER_TIMEOUT = 3600  # seconds for uploads/downloads
CHUNK = 1024 * 1024

STATUS = {
    10: "Completed",
    20: "Pending",
    30: "Running",
    40: "Stopping",
    50: "Stopped",
    60: "Error",
}
ACTIVE_STATUS = (20, 30, 40)

# cloud.cfdfeaservice.it is behind Cloudflare, which rejects the default
# "Python-urllib/x.y" user agent (error 1010): always send our own.
try:
    from . import __version__ as _VERSION
except ImportError:
    _VERSION = "dev"
USER_AGENT = f"cloudHPC-FreeCAD/{_VERSION}"


class APIError(Exception):
    pass


def base_url():
    """API base URL. CLOUDHPC_BASEURL can point to another server (e.g. staging)."""
    host = os.environ.get("CLOUDHPC_BASEURL", DEFAULT_BASEURL).strip().rstrip("/")
    if not host.startswith("http"):
        host = "https://" + host
    return host


def simulation_page(sim_id):
    return f"{base_url()}/en/simulation/view/{sim_id}"


class _ProgressReader:
    """File wrapper reporting upload progress."""

    def __init__(self, fobj, size, callback):
        self.fobj = fobj
        self.size = size
        self.done = 0
        self.callback = callback

    def read(self, n=-1):
        data = self.fobj.read(CHUNK if n is None or n < 0 else min(n, CHUNK))
        self.done += len(data)
        if self.callback and self.size:
            self.callback(self.done, self.size)
        return data

    def __len__(self):
        return self.size


def _server_error(code, path):
    return (f"cloudHPC server error (HTTP {code} on {path}). Nothing was started or billed. "
            "Please try again in a few minutes; if it persists, write to support.")


class CloudHPC:
    def __init__(self, apikey):
        self.apikey = (apikey or "").strip()
        self.api = base_url() + "/api/v2"

    # low level ---------------------------------------------------------------
    def _call(self, method, path, body=None):
        data = None
        headers = {"X-API-Key": self.apikey, "Accept": "application/json",
                   "User-Agent": USER_AGENT}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.api + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                raw = r.read()
                code = r.status
        except urllib.error.HTTPError as e:
            raw = e.read()
            code = e.code
        except (urllib.error.URLError, OSError) as e:
            raise APIError(f"Connection error: {e}") from e

        try:
            reply = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            if code >= 500:
                raise APIError(_server_error(code, path))
            raise APIError(f"HTTP {code}: non-JSON reply from {path}")

        if isinstance(reply, dict) and "cloudflare" in str(reply.get("type", "")):
            raise APIError(f"Request blocked by the cloudHPC firewall ({reply.get('title', code)})")
        if isinstance(reply, dict) and reply.get("errors"):
            err = reply["errors"]
            raise APIError(str(err[0] if isinstance(err, list) else err))
        if code == 401 or code == 403:
            raise APIError("API key not valid or API access not enabled for this account")
        if code >= 500:
            raise APIError(_server_error(code, path))
        if code >= 400:
            raise APIError(f"HTTP {code} on {path}")
        if not isinstance(reply, dict) or "response" not in reply:
            raise APIError(f"Unexpected reply from {path}")
        return reply["response"]

    # options -----------------------------------------------------------------
    def cpu_options(self):
        return [int(v) for v in self._call("GET", "/simulation/view-cpu")]

    def ram_options(self):
        return [str(v) for v in self._call("GET", "/simulation/view-ram")]

    def script_options(self):
        return [str(v) for v in self._call("GET", "/simulation/view-scripts")]

    # storage -----------------------------------------------------------------
    def upload(self, local_path, dirname, filename=UPLOAD_NAME, progress=None):
        """Upload local_path to the storage as dirname/filename (signed URL, raw PUT)."""
        reply = self._call("POST", "/storage/upload-url", {
            "dirname": dirname,
            "filename": filename,
            "contentType": UPLOAD_CONTENT_TYPE,
        })
        url = reply.get("url") if isinstance(reply, dict) else None
        if not url:
            raise APIError("storage/upload-url did not return an upload URL")

        size = os.path.getsize(local_path)
        with open(local_path, "rb") as f:
            body = _ProgressReader(f, size, progress)
            req = urllib.request.Request(url, data=body, method="PUT", headers={
                "Content-Type": UPLOAD_CONTENT_TYPE,
                "Content-Length": str(size),
                "User-Agent": USER_AGENT,
            })
            try:
                with urllib.request.urlopen(req, timeout=TRANSFER_TIMEOUT) as r:
                    if r.status >= 300:
                        raise APIError(f"Upload failed: HTTP {r.status}")
            except urllib.error.HTTPError as e:
                raise APIError(f"Upload failed: HTTP {e.code} {e.read()[:200]!r}") from e
            except (urllib.error.URLError, OSError) as e:
                raise APIError(f"Upload failed: {e}") from e

        # refresh the storage listing so the new file is seen at once
        try:
            self._call("DELETE", "/user/delete-cache")
        except APIError:
            pass

    def file_id(self, path):
        reply = self._call("POST", "/storage/view-by-path", {"path": path})
        return reply.get("id") if isinstance(reply, dict) else None

    def _pages(self, path_fmt, max_pages):
        """Iterate over a paged storage listing. The API may ignore the page number
        and return the same items again: stop as soon as a page brings nothing new."""
        seen = set()
        for page in range(1, max_pages + 1):
            items = self._call("GET", path_fmt.format(page=page)) or []
            new = [it for it in items if it.get("id") not in seen]
            if not new:
                return
            seen.update(it.get("id") for it in new)
            yield from new

    def folder_id(self, folder):
        """Id of a storage folder (sub-folders allowed, e.g. "projects/beam_01")."""
        try:
            fid = self.file_id(folder)
            if fid:
                return fid
        except APIError:
            pass
        parts = [p for p in folder.split("/") if p]
        fid = None
        for depth, part in enumerate(parts):
            path_fmt = ("/storage/index/name/asc/{page}" if depth == 0
                        else f"/storage/index/size/desc/parent_id/{fid}/{{page}}")
            found = None
            for it in self._pages(path_fmt, 50):
                name = (it.get("name") or "").rstrip("/")
                if it.get("basename") == part or name in (part, "/".join(parts[:depth + 1])):
                    found = it.get("id")
                    break
            if not found:
                raise APIError(f"Storage folder '{folder}' not found "
                               "(files are deleted after 60 days)")
            fid = found
        return fid

    def folder_files(self, folder_id):
        """Files in a folder, largest first (result archives come first)."""
        return list(self._pages(f"/storage/index/size/desc/parent_id/{folder_id}/{{page}}", 10))

    def download_url(self, file_id, wait=60):
        t0 = time.time()
        while True:
            reply = self._call("GET", f"/storage/view-url/{file_id}")
            url = reply.get("mediaLink") if isinstance(reply, dict) else None
            if url:
                return url
            if time.time() - t0 > wait:
                raise APIError("Download link not ready, try again in a minute")
            time.sleep(2)

    @staticmethod
    def download(url, dest, progress=None):
        tmp = dest + ".part"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=TRANSFER_TIMEOUT) as r, open(tmp, "wb") as f:
                size = int(r.headers.get("Content-Length") or 0)
                done = 0
                while True:
                    chunk = r.read(CHUNK)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, size)
        except (urllib.error.URLError, OSError) as e:
            raise APIError(f"Download failed: {e}") from e
        os.replace(tmp, dest)

    # simulations -------------------------------------------------------------
    def add_simulation(self, cpu, ram, script, folder, regular=False):
        body = {"cpu": int(cpu), "ram": ram, "script": script, "folder": folder}
        if regular:
            body["nopre"] = 1
        return self._call("POST", "/simulation/add", body)

    def simulation(self, sim_id):
        return self._call("GET", f"/simulation/view-short/{sim_id}")

    def stop(self, sim_id, soft=True):
        return self._call("PUT", f"/simulation/stop/{sim_id}",
                          {"signal": "SIGTSTP" if soft else "SIGINT"})
