"""A site login the user saves in the app (USDB), kept in the settings file
like the Last.fm key, with the password encrypted for this Windows user
(DPAPI, the store Windows Credential Manager uses): another account or
another PC can't read it back.  Elsewhere (tests, other systems) it is only
encoded, and `protected()` says so.  No Tk, no extra packages."""
import base64
import ctypes
import os

from . import settings


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def protected():
    """True when passwords are encrypted (Windows DPAPI is there)."""
    return os.name == "nt" and hasattr(ctypes, "windll")


def _dpapi(data, encrypt):
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):
        raise OSError("Windows couldn't " + ("protect" if encrypt else "read") +
                      " the saved password")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def seal(text):
    raw = text.encode("utf-8")
    if protected():
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return "plain:" + base64.b64encode(raw).decode("ascii")


def unseal(token):
    kind, _, b64 = (token or "").partition(":")
    raw = base64.b64decode(b64.encode("ascii")) if b64 else b""
    if kind == "dpapi":
        return _dpapi(raw, False).decode("utf-8")
    if kind == "plain":
        return raw.decode("utf-8")
    return ""


def save_login(site, user, password, validated=False):
    """Remember (user, password) for a site ("usdb"); blank user forgets it.
    validated: the site accepted them (the app only saves a login that signed
    in, and only then offers what needs it)."""
    if not user:
        settings.put(f"{site}_login", None)
        return
    settings.put(f"{site}_login", {"user": user, "password": seal(password),
                                   "validated": bool(validated)})


def has_valid_login(site):
    """A saved login the site accepted when it was entered."""
    got = settings.get(f"{site}_login")
    return isinstance(got, dict) and bool(got.get("validated")) and load_login(site) is not None


def load_login(site):
    """-> (user, password) or None.  A password that can't be decrypted any
    more (another Windows user, a reinstalled PC) counts as no login."""
    got = settings.get(f"{site}_login")
    if not isinstance(got, dict) or not got.get("user"):
        return None
    try:
        return got["user"], unseal(got.get("password", ""))
    except (OSError, ValueError):
        return None
