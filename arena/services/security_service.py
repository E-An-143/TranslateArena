"""User-scoped Windows DPAPI. No insecure fallback persistence."""
import ctypes
import os
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from arena.config import (AMD_TOKEN_FACTORY_BASE_URL, DEFAULT_PROVIDER, LEGACY_API_DEFAULTS, PROVIDERS,
                          SYSTEMONE_PROVIDER, SYSTEMONE_ROLE_ID)
from arena.models import CREDENTIAL_ROLE_IDS, ROLE_IDS

CREDENTIAL_PROVIDERS = (*PROVIDERS, SYSTEMONE_PROVIDER)


class SecurityError(Exception):
    pass


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer


def _dpapi(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        raise SecurityError("只有 Windows 可持久保存 Key；当前开发会话中的 Key 不会写入磁盘。")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    incoming, buffer = _blob(data)
    entropy, entropy_buffer = _blob(b"TranslateArena.credentials.v1")
    outgoing = DATA_BLOB()
    if protect:
        func = crypt32.CryptProtectData
        func.argtypes = [ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(DATA_BLOB),
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
        description = "Translate Arena API Credential"
    else:
        func = crypt32.CryptUnprotectData
        func.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.POINTER(DATA_BLOB),
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
        description = None
    func.restype = wintypes.BOOL
    # CRYPTPROTECT_UI_FORBIDDEN, and deliberately no LOCAL_MACHINE flag.
    if not func(ctypes.byref(incoming), description, ctypes.byref(entropy), None, None, 1, ctypes.byref(outgoing)):
        raise SecurityError("无法访问 Windows 加密凭据，请重新输入 Key。")
    try:
        return ctypes.string_at(outgoing.pbData, outgoing.cbData)
    finally:
        kernel32.LocalFree(outgoing.pbData)


class SecurityService:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self._session = {}

    def _path(self, name, provider, base_url):
        if name not in CREDENTIAL_ROLE_IDS or provider not in CREDENTIAL_PROVIDERS:
            raise SecurityError("无效的凭据名称")
        if provider == DEFAULT_PROVIDER:
            return self.directory / (name + ".dpapi")
        if provider == SYSTEMONE_PROVIDER and name != SYSTEMONE_ROLE_ID:
            raise SecurityError("无效的凭据名称")
        if base_url == "":
            raise SecurityError("请先在设置中应用 Base URL。")
        filename = f"{name}.{provider}"
        legacy_url = AMD_TOKEN_FACTORY_BASE_URL if provider == SYSTEMONE_PROVIDER else LEGACY_API_DEFAULTS[provider][0]
        if base_url is not None and base_url != legacy_url:
            # A change of gateway or API prefix must never reuse a previous address's key.
            filename += "." + sha256(base_url.encode("utf-8")).hexdigest()
        return self.directory / (filename + ".dpapi")

    @staticmethod
    def validate_key(key: str) -> str:
        key = key.strip()
        if not key:
            raise SecurityError("请输入 API Key。")
        if not key.isascii() or not key.isprintable() or any(c.isspace() for c in key) or len(key) > 512:
            raise SecurityError("API Key 格式无效，请检查是否粘贴了空格或其他内容。")
        return key

    def set(self, name: str, key: str, provider: str = DEFAULT_PROVIDER, base_url: str | None = None):
        path = self._path(name, provider, base_url)
        self._set_key(path, self.validate_key(key))

    def _set_key(self, path, key):
        if self.persistent:
            self._write_encrypted(path, _dpapi(key.encode("utf-8"), True))
        self._session[path.name] = key

    @staticmethod
    def _write_encrypted(path, encrypted):
        temp = NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False)
        temporary = Path(temp.name)
        try:
            with temp:
                temp.write(encrypted)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    @contextmanager
    def replace_key(self, name, key, provider, base_url):
        """Restore the previous credential if saving its associated settings fails."""
        if not key:
            yield
            return
        with self._change_key(self._path(name, provider, base_url), self.validate_key(key)):
            yield

    @contextmanager
    def clear_role(self, name):
        """Clear credentials for this role across addresses and formats."""
        if name not in CREDENTIAL_ROLE_IDS:
            raise SecurityError("无效的凭据名称")
        filenames = {path.name for path in self.directory.glob(f"{name}.*.dpapi")}
        filenames.update(filename for filename in self._session if filename.startswith(f"{name}."))
        filenames.add(f"{name}.dpapi")
        with ExitStack() as changes:
            for filename in sorted(filenames):
                changes.enter_context(self._change_key(self.directory / filename, ""))
            yield

    @contextmanager
    def _change_key(self, path, key):
        previous_key = self._session.get(path.name)
        previous_file = None
        changes_file = self.persistent or not key
        if changes_file:
            try:
                previous_file = path.read_bytes()
            except FileNotFoundError:
                pass
        if key:
            self._set_key(path, key)
        else:
            self._delete_key(path)
        try:
            yield
        except Exception:
            self._session.pop(path.name, None)
            if changes_file:
                if previous_file is None:
                    path.unlink(missing_ok=True)
                else:
                    self._write_encrypted(path, previous_file)
            if previous_key is not None:
                self._session[path.name] = previous_key
            raise

    def get(self, name: str, provider: str = DEFAULT_PROVIDER, base_url: str | None = None) -> str:
        path = self._path(name, provider, base_url)
        if path.name in self._session:
            return self._session[path.name]
        if os.name == "nt" and path.exists():
            try:
                key = _dpapi(path.read_bytes(), False).decode("utf-8")
            except (OSError, UnicodeError):
                raise SecurityError("无法访问 Windows 加密凭据，请重新输入 Key。") from None
            self._session[path.name] = key
            return key
        return ""

    def delete(self, name, provider=DEFAULT_PROVIDER, base_url=None):
        self._delete_key(self._path(name, provider, base_url))

    def _delete_key(self, path):
        path.unlink(missing_ok=True)
        self._session.pop(path.name, None)

    def masked(self, name, provider=DEFAULT_PROVIDER, base_url=None):
        if base_url == "":
            return "未配置"
        try:
            key = self.get(name, provider, base_url)
            return "•" * len(key) if key else "未配置"
        except SecurityError:
            return "需要重新配置"

    def snapshot(self, roles=None, systemone_base_url=AMD_TOKEN_FACTORY_BASE_URL):
        result = {}
        for name in ROLE_IDS:
            config = roles[name] if roles is not None else None
            mask = self.masked(name, config.provider, config.base_url) if config is not None else self.masked(name)
            result[name] = {"configured": mask not in ("未配置", "需要重新配置"), "mask": mask}
        sys_mask = self.masked(SYSTEMONE_ROLE_ID, SYSTEMONE_PROVIDER, systemone_base_url)
        result[SYSTEMONE_ROLE_ID] = {"configured": sys_mask not in ("未配置", "需要重新配置"), "mask": sys_mask}
        return result

    @property
    def persistent(self):
        return os.name == "nt"
