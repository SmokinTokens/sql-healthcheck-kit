"""A new file on Windows that only this user, administrators and the system can read.

TESTED IN ONE SETUP ONLY, on 31 December 2026: English Windows Server 2025, Python 3.13, a local
NTFS drive. Most tests run on Linux with fake answers of Windows. See docs/windows.md.

sqlhc/label.py uses it for the list with the real names. Windows has no Unix file mode, so the
file gets an access list of its own. That list is set in the call that makes the file, so there
is no moment at which others can open it, and it is protected: the rights of the folder never
come in, also not after a move on the same drive. (win_sqlcmd.py puts its temporary file in a
private folder, which Python 3.13 can make. A file in such a folder only inherits its rights, and
can lose them after a move to another folder. That is not enough for a file that stays.)

A drive without access rights ignores the access list without an error. So problem() reads back
what the drive really stored, before a name goes into the file.

Only the standard library. ctypes and msvcrt are imported when a function runs, so nothing
changes for Linux and macOS.
"""
import contextlib
import os
import re

# SY = the system, BA = the Administrators group. P = protected, FA = all rights to the file.
RIGHTS = "O:{user}D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;{user})"
OWNER_AND_DACL = 0x1 | 0x4  # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
FILE_PERSISTENT_ACLS = 0x8  # "the volume preserves and enforces access control lists"
LOCAL_DRIVES = (2, 3, 6)  # DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_RAMDISK


def on_windows():
    return os.name == "nt"


def odd_path(path):
    r"""True for a hidden stream (file:name) and for \\?\C:\x or \\.\C:\x, a second spelling of an ordinary path."""
    return path.startswith(("\\\\?\\", "\\\\.\\")) or ":" in os.path.splitdrive(path)[1]


def _dlls():
    """(kernel32, advapi32) with the types of each function that is used here."""
    import ctypes
    from ctypes import wintypes as w
    k, a = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32", use_last_error=True)
    out = ctypes.POINTER(ctypes.c_void_p)
    for f, result, args in (
            (k.CreateFileW, w.HANDLE, [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]),
            (k.CloseHandle, w.BOOL, [w.HANDLE]),
            (k.LocalFree, w.LPVOID, [w.LPVOID]),
            (k.GetCurrentProcess, w.HANDLE, []),
            (k.GetVolumeInformationByHandleW, w.BOOL,
             [w.HANDLE, w.LPWSTR, w.DWORD, w.LPDWORD, w.LPDWORD, w.LPDWORD, w.LPWSTR, w.DWORD]),
            (k.GetFinalPathNameByHandleW, w.DWORD, [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD]),
            (k.GetDriveTypeW, w.UINT, [w.LPCWSTR]),
            (a.OpenProcessToken, w.BOOL, [w.HANDLE, w.DWORD, w.LPHANDLE]),
            (a.GetTokenInformation, w.BOOL, [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, w.LPDWORD]),
            (a.ConvertSidToStringSidW, w.BOOL, [w.LPVOID, out]),
            (a.ConvertStringSecurityDescriptorToSecurityDescriptorW, w.BOOL, [w.LPCWSTR, w.DWORD, out, w.LPDWORD]),
            (a.ConvertSecurityDescriptorToStringSecurityDescriptorW, w.BOOL,
             [w.LPVOID, w.DWORD, w.DWORD, out, w.LPDWORD]),
            (a.GetSecurityInfo, w.DWORD, [w.HANDLE, ctypes.c_int, w.DWORD, out, out, out, out, out])):
        f.restype, f.argtypes = result, args
    return k, a


def _error(path=None, code=None):
    import ctypes
    code = ctypes.get_last_error() if code is None else code
    return OSError(None, ctypes.FormatError(code), path, code)


def _user_sid():
    """The SID of the user of this process, as text."""
    import ctypes
    from ctypes import wintypes as w
    k, a = _dlls()
    token, size, text = w.HANDLE(), w.DWORD(), ctypes.c_void_p()
    if not a.OpenProcessToken(k.GetCurrentProcess(), 0x8, ctypes.byref(token)):  # TOKEN_QUERY
        raise _error()
    try:
        buf = (ctypes.c_void_p * 32)()  # TOKEN_USER is a pointer and a number, then a SID of 68 bytes at most
        if not a.GetTokenInformation(token, 1, buf, ctypes.sizeof(buf), ctypes.byref(size)):  # TokenUser
            raise _error()
        if not a.ConvertSidToStringSidW(buf[0], ctypes.byref(text)):
            raise _error()
    finally:
        k.CloseHandle(token)
    try:
        return ctypes.wstring_at(text.value)
    finally:
        k.LocalFree(text)


def _descriptor(k, a, text):
    """A security descriptor from its text form. The caller frees it with LocalFree."""
    import ctypes
    sd = ctypes.c_void_p()
    if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(text, 1, ctypes.byref(sd), None):
        raise _error()
    return sd


def _as_text(k, a, sd):
    import ctypes
    text = ctypes.c_void_p()
    if not a.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, OWNER_AND_DACL, ctypes.byref(text), None):
        raise _error()
    try:
        return ctypes.wstring_at(text.value)
    finally:
        k.LocalFree(text)


def _wanted():
    """The rights that the file must have, as Windows itself writes them (it has short names for some SIDs)."""
    k, a = _dlls()
    sd = _descriptor(k, a, RIGHTS.format(user=_user_sid()))
    try:
        return _as_text(k, a, sd)
    finally:
        k.LocalFree(sd)


def _stored(handle):
    """The rights that the drive stored for the open file, in the same form."""
    import ctypes
    k, a = _dlls()
    sd = ctypes.c_void_p()
    code = a.GetSecurityInfo(handle, 1, OWNER_AND_DACL, None, None, None, None, ctypes.byref(sd))  # SE_FILE_OBJECT
    if code:
        raise _error(code=code)
    try:
        return _as_text(k, a, sd)
    finally:
        k.LocalFree(sd)


def _volume_flags(handle):
    import ctypes
    from ctypes import wintypes as w
    k, _ = _dlls()
    flags = w.DWORD()
    if not k.GetVolumeInformationByHandleW(handle, None, 0, None, None, ctypes.byref(flags), None, 0):
        raise _error()
    return flags.value


def _final_path(handle):
    r"""The path of the open file without links: \\?\C:\... or \\?\UNC\server\share\..."""
    import ctypes
    k, _ = _dlls()
    buf = ctypes.create_unicode_buffer(32768)
    if not 0 < k.GetFinalPathNameByHandleW(handle, buf, len(buf), 0) < len(buf):
        raise _error()
    return buf.value


def _drive_type(root):
    return _dlls()[0].GetDriveTypeW(root)


def _handle(fd):
    import msvcrt
    return msvcrt.get_osfhandle(fd)


def create(path):
    """Make a new file with private rights and return its file descriptor. An old file is never opened."""
    import ctypes
    import msvcrt
    from ctypes import wintypes as w

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", w.DWORD), ("lpSecurityDescriptor", w.LPVOID), ("bInheritHandle", w.BOOL)]

    k, a = _dlls()
    sd = _descriptor(k, a, RIGHTS.format(user=_user_sid()))
    bad = handle = w.HANDLE(-1).value  # INVALID_HANDLE_VALUE
    try:
        attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), sd, False)
        # GENERIC_WRITE | READ_CONTROL | FILE_READ_ATTRIBUTES (the last two for problem() and fstat()),
        # no sharing, CREATE_NEW, FILE_ATTRIBUTE_NORMAL
        handle = k.CreateFileW(path, 0x40000000 | 0x20000 | 0x80, 0, ctypes.byref(attributes), 1, 0x80, None)
        if handle == bad:
            raise _error(path)
        return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_NOINHERIT)
    except BaseException:  # also Ctrl+C: the caller does not know this file yet
        if handle != bad:
            k.CloseHandle(handle)
            with contextlib.suppress(OSError):
                os.unlink(path)
        raise
    finally:
        k.LocalFree(sd)


def _same_rights(stored, wanted):
    """Equal owner, protection and entries. AI and AR are notes about inheritance and give no rights."""
    def plain(text):
        return re.sub(r"(?<=D:)[A-Z]*", lambda m: re.sub("AI|AR", "", m.group(0)), text, count=1)
    return plain(stored) == plain(wanted)


def problem(fd):
    """Why others may be able to read this open file, or "" when only the wanted accounts can.

    Whatever cannot be read counts as a problem."""
    handle = _handle(fd)
    try:
        path = _final_path(handle)
        if not re.match(r"\\\\\?\\[A-Za-z]:\\", path) or _drive_type(path[4:7]) not in LOCAL_DRIVES:
            return "it is not on a local drive, so another computer decides who can read it"
        if not _volume_flags(handle) & FILE_PERSISTENT_ACLS:
            return "this drive has no access rights (for example FAT32 or exFAT), so others can read it"
        if not _same_rights(_stored(handle), _wanted()):
            return "the drive did not keep the access rights that the tool gave it"
    except OSError as e:
        return f"Windows did not show its access rights ({e.strerror or type(e).__name__})"
    return ""
