# SPDX-License-Identifier: GPL-3.0-or-later
# cloudHPC add-on for FreeCAD - API key storage in the operating system's secret store
#
# Order of preference:
#   1. "keyring" Python package, if installed (Windows Credential Manager,
#      macOS Keychain, Secret Service / KWallet on Linux)
#   2. native store without extra packages:
#        Windows -> DPAPI (CryptProtectData, encrypted for the current Windows user)
#        macOS   -> Keychain through the "security" command
#        Linux   -> Secret Service through "secret-tool" (libsecret)
#   3. last resort: plain file readable by the owner only (0600), with a warning
#
# The key is never written to FreeCAD's parameters (user.cfg) or to the log.

import os
import shutil
import subprocess
import sys

SERVICE = "cloudHPC-FreeCAD"
ACCOUNT = "apikey"


def _data_dir():
    try:
        import FreeCAD
        base = FreeCAD.getUserAppDataDir()
    except Exception:
        base = os.path.join(os.path.expanduser("~"), ".cfscloudhpc")
    d = os.path.join(base, "cloudHPC")
    os.makedirs(d, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


# ---------------------------------------------------------------------------
# 1. keyring
# ---------------------------------------------------------------------------
def _keyring():
    try:
        import keyring
        from keyring.backends import fail
        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
        return keyring
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 2a. Windows DPAPI
# ---------------------------------------------------------------------------
def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = BLOB()
    entropy_raw = SERVICE.encode()
    ebuf = ctypes.create_string_buffer(entropy_raw, len(entropy_raw))
    entropy = BLOB(len(entropy_raw), ctypes.cast(ebuf, ctypes.POINTER(ctypes.c_char)))
    CRYPTPROTECT_UI_FORBIDDEN = 0x01
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(blob_in), "cloudHPC API key", ctypes.byref(entropy),
                                      None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, ctypes.byref(entropy),
                                        None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out))
    if not ok:
        raise OSError("DPAPI call failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_file():
    return os.path.join(_data_dir(), "apikey.dpapi")


# ---------------------------------------------------------------------------
# 2b. macOS Keychain ("security -i" reads commands from stdin: the key never
#     appears in the process list)
# ---------------------------------------------------------------------------
def _mac_security(command):
    return subprocess.run(["security", "-i"], input=command + "\n", text=True,
                          capture_output=True, timeout=20)


# ---------------------------------------------------------------------------
# 2c. Linux secret-tool (reads the secret from stdin)
# ---------------------------------------------------------------------------
def _secret_tool():
    return shutil.which("secret-tool")


# ---------------------------------------------------------------------------
# 3. fallback file
# ---------------------------------------------------------------------------
def _plain_file():
    return os.path.join(_data_dir(), "apikey")


# ---------------------------------------------------------------------------
# public functions
# ---------------------------------------------------------------------------
def save(key):
    """Store the key. Returns a short description of where it was stored."""
    key = key.strip()
    delete()  # one copy only

    kr = _keyring()
    if kr:
        try:
            kr.set_password(SERVICE, ACCOUNT, key)
            return "system keyring"
        except Exception:
            pass

    if sys.platform.startswith("win"):
        try:
            with open(_dpapi_file(), "wb") as f:
                f.write(_dpapi(key.encode("utf-8"), True))
            return "Windows DPAPI (encrypted for your user)"
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            esc = key.replace("\\", "\\\\").replace('"', '\\"')
            r = _mac_security(f'add-generic-password -U -a {ACCOUNT} -s {SERVICE} -w "{esc}"')
            if r.returncode == 0 and load_from_mac():
                return "macOS Keychain"
        except Exception:
            pass
    elif _secret_tool():
        try:
            r = subprocess.run([_secret_tool(), "store", "--label=cloudHPC API key",
                                "service", SERVICE, "account", ACCOUNT],
                               input=key, text=True, capture_output=True, timeout=20)
            if r.returncode == 0:
                return "Secret Service (secret-tool)"
        except Exception:
            pass

    fd = os.open(_plain_file(), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key)
    try:
        os.chmod(_plain_file(), 0o600)
    except OSError:
        pass
    return "PLAIN FILE readable by your user only (no system keyring found)"


def load_from_mac():
    try:
        r = subprocess.run(["security", "find-generic-password", "-a", ACCOUNT, "-s", SERVICE, "-w"],
                           capture_output=True, text=True, timeout=20)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def load():
    kr = _keyring()
    if kr:
        try:
            v = kr.get_password(SERVICE, ACCOUNT)
            if v:
                return v
        except Exception:
            pass

    if sys.platform.startswith("win") and os.path.isfile(_dpapi_file()):
        try:
            with open(_dpapi_file(), "rb") as f:
                return _dpapi(f.read(), False).decode("utf-8")
        except Exception:
            pass
    elif sys.platform == "darwin":
        v = load_from_mac()
        if v:
            return v
    elif _secret_tool():
        try:
            r = subprocess.run([_secret_tool(), "lookup", "service", SERVICE, "account", ACCOUNT],
                               capture_output=True, text=True, timeout=20)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except Exception:
            pass

    try:
        with open(_plain_file()) as f:
            return f.read().strip()
    except OSError:
        return ""


def delete():
    kr = _keyring()
    if kr:
        try:
            kr.delete_password(SERVICE, ACCOUNT)
        except Exception:
            pass
    if sys.platform.startswith("win"):
        _remove(_dpapi_file())
    elif sys.platform == "darwin":
        try:
            subprocess.run(["security", "delete-generic-password", "-a", ACCOUNT, "-s", SERVICE],
                           capture_output=True, timeout=20)
        except Exception:
            pass
    elif _secret_tool():
        try:
            subprocess.run([_secret_tool(), "clear", "service", SERVICE, "account", ACCOUNT],
                           capture_output=True, timeout=20)
        except Exception:
            pass
    _remove(_plain_file())


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
