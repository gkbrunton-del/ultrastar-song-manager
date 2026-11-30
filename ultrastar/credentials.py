"""A site login the user saves in the app (USDB).  The username and "it
signed in" go in the settings file like the Last.fm key; the password goes
into the user's Windows Credential Manager (Control Panel > Credential
Manager > Windows Credentials, entry "UltraStarSongManager:usdb"), never
into a file of ours.

`vault` is the password store: Windows Credential Manager through advapi32
(CredWriteW / CredReadW / CredDeleteW, no extra package).  Where there is no
Credential Manager (not Windows), no password can be saved.  Tests swap in
an in-memory store (conftest).  No Tk."""
import ctypes
import os

from . import settings

TARGET = "UltraStarSongManager:{site}"


class _CREDENTIAL(ctypes.Structure):
    _fields_ = [("Flags", ctypes.c_uint32), ("Type", ctypes.c_uint32),
                ("TargetName", ctypes.c_wchar_p), ("Comment", ctypes.c_wchar_p),
                ("LastWritten", ctypes.c_uint64), ("CredentialBlobSize", ctypes.c_uint32),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                ("Persist", ctypes.c_uint32), ("AttributeCount", ctypes.c_uint32),
                ("Attributes", ctypes.c_void_p), ("TargetAlias", ctypes.c_wchar_p),
                ("UserName", ctypes.c_wchar_p)]


CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE = 1, 2
ERROR_NOT_FOUND = 1168


class WindowsVault:
    """The current Windows user's Credential Manager (generic credentials)."""

    @staticmethod
    def available():
        return os.name == "nt" and hasattr(ctypes, "windll")

    def write(self, target, user, password):
        blob = password.encode("utf-16-le")
        buf = ctypes.create_string_buffer(blob, len(blob))
        cred = _CREDENTIAL(Type=CRED_TYPE_GENERIC, TargetName=target,
                           Comment="UltraStar Song Manager", CredentialBlobSize=len(blob),
                           CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)),
                           Persist=CRED_PERSIST_LOCAL_MACHINE, UserName=user)
        if not ctypes.windll.advapi32.CredWriteW(ctypes.byref(cred), 0):
            raise OSError(f"Windows Credential Manager refused the password "
                          f"(error {ctypes.GetLastError()})")

    def read(self, target):
        """-> (user, password) or None."""
        p = ctypes.POINTER(_CREDENTIAL)()
        if not ctypes.windll.advapi32.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
            return None
        try:
            c = p.contents
            pw = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-16-le")
            return c.UserName or "", pw
        finally:
            ctypes.windll.advapi32.CredFree(p)

    def delete(self, target):
        if not ctypes.windll.advapi32.CredDeleteW(target, CRED_TYPE_GENERIC, 0):
            if ctypes.GetLastError() != ERROR_NOT_FOUND:
                raise OSError("Windows Credential Manager couldn't remove the password")


vault = WindowsVault()


def available():
    """Can a password be saved here (Windows Credential Manager)?"""
    return vault.available()


def save_login(site, user, password, validated=False):
    """Remember (user, password) for a site ("usdb"): the password in Windows
    Credential Manager, the username in the settings file.  validated: the
    site accepted them (the app only saves a login that signed in, and only
    then offers what needs it).  A blank user forgets the login."""
    target = TARGET.format(site=site)
    if not user:
        settings.put(f"{site}_login", None)
        if available():
            vault.delete(target)
        return
    if not available():
        raise OSError("no Windows Credential Manager here to keep the password in")
    vault.write(target, user, password)
    settings.put(f"{site}_login", {"user": user, "validated": bool(validated),
                                   "store": "Windows Credential Manager"})


def load_login(site):
    """-> (user, password) or None (nothing saved, or the password is gone
    from Credential Manager)."""
    got = settings.get(f"{site}_login")
    if not isinstance(got, dict) or not got.get("user") or not available():
        return None
    try:
        cred = vault.read(TARGET.format(site=site))
    except OSError:
        return None
    return (got["user"], cred[1]) if cred else None


def has_valid_login(site):
    """A saved login the site accepted when it was entered."""
    got = settings.get(f"{site}_login")
    return isinstance(got, dict) and bool(got.get("validated")) and load_login(site) is not None
