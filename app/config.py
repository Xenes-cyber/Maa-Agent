import errno
import json
import math
import os
import shutil
import subprocess
import threading
import time
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TypeVar, overload
from uuid import uuid4

from .errors import ConfigurationError


def project_root(package):
    """Resolve the data home without creating files during a read-only import."""
    if configured := os.environ.get('MAA_AGENT_ROOT'):
        return Path(configured).expanduser().resolve()
    package = package.resolve()
    if package.name == 'app' and (package.parent / 'pyproject.toml').is_file():
        return package.parent
    if os.name == 'nt':
        location = os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local'
    else:
        location = os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share'
    return (Path(location).expanduser() / 'Maa-Agent').resolve()


ROOT = project_root(Path(__file__).parent)
_FILE_LOCKS = {}
_FILE_LOCKS_GUARD = threading.Lock()


def _file_lock_key(path):
    """Use one local mutex for ordinary and extended spellings of a resolved Windows path."""
    prefix = '\\\\?\\'
    if not path.drive.startswith(prefix):
        return path
    suffix = str(path)[len(prefix):]
    if suffix[:4].lower() == 'unc\\':
        return Path('\\\\' + suffix[4:])
    if suffix[1:3] == ':\\':
        return Path(suffix)
    return path


@contextmanager
def file_lock(path, timeout=10):
    """Serialize local writers within an explicit monotonic wait budget."""
    import msvcrt
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout < 0:
        raise ValueError('File lock timeout requires finite nonnegative seconds')
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _FILE_LOCKS_GUARD:
        mutex = _FILE_LOCKS.setdefault(_file_lock_key(path), threading.Lock())
    deadline = time.monotonic() + timeout
    if not mutex.acquire(timeout=timeout):
        raise TimeoutError(f'File lock wait exceeded {timeout:g}s: {path}')
    try:
        with path.open('a+b') as file:
            while True:
                file.seek(0)
                try:
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(f'File lock wait exceeded {timeout:g}s: {path}') from error
                    time.sleep(min(.05, remaining))
            try:
                # Windows permits locking the first byte before it exists. A
                # second process must also own that byte before initializing it.
                file.seek(0, os.SEEK_END)
                if file.tell() == 0:
                    file.write(b'0')
                    file.flush()
                yield
            finally:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        mutex.release()


def local_options() -> dict[str, str]:
    """Read project settings as data. Environment variables retain precedence."""
    values = {}
    dotenv = ROOT / '.env'
    if dotenv.is_file():
        for line in dotenv.read_text(encoding='utf-8-sig').splitlines():
            key, sep, value = line.strip().removeprefix('export ').partition('=')
            if sep and key.startswith('MAA_'):
                values[key] = value.strip().strip('\"\'')
    source = Path(os.environ.get('MAA_AGENT_SETTINGS', ROOT / 'config/agent.toml'))
    if source.is_file():
        values.update({f'MAA_AGENT_{key.upper()}': str(value)
                       for key, value in tomllib.loads(source.read_text(encoding='utf-8-sig')).items()})
    return values


_Default = TypeVar('_Default')


@overload
def option(name: str) -> str | None: ...


@overload
def option(name: str, default: _Default) -> str | _Default: ...


def option(name: str, default: _Default | None = None) -> str | _Default | None:
    return os.environ[name] if name in os.environ else local_options().get(name, default)


CLIENT_TYPES = ('Official', 'Bilibili', 'YoStarEN', 'YoStarJP', 'YoStarKR', 'txwy')


def startup_client(explicit=None):
    value = explicit if explicit is not None else option('MAA_AGENT_CLIENT_TYPE')
    if value is not None and value not in CLIENT_TYPES:
        raise ValueError('Unsupported client_type. For mainland China select Official or Bilibili')
    return value


def project_path(value):
    path = Path(os.path.expandvars(str(value))).expanduser()
    return (path if path.is_absolute() else ROOT / path).resolve()


RUNTIME = (Path(os.environ['MAA_AGENT_RUNTIME_DIR']).expanduser().resolve()
           if 'MAA_AGENT_RUNTIME_DIR' in os.environ else project_path(option('MAA_AGENT_RUNTIME_DIR', '.runtime')))
DATA = project_path(option('MAA_AGENT_ACCOUNT_DATA_DIR', 'data'))
RUNS = project_path(option('MAA_AGENT_RUNS_DIR', DATA / 'runs'))


def worker_directory():
    # RUNS and RUNTIME can both be redirected outside a fresh wheel's home.
    ROOT.mkdir(parents=True, exist_ok=True)
    return str(ROOT)


def desktop_data_dir():
    """Persistent local links for a desktop installation, separate from the cache."""
    return ROOT / 'data/maa-desktop'


def child_environment():
    env = os.environ.copy()
    env.update(MAA_AGENT_ROOT=str(ROOT), MAA_AGENT_RUNTIME_DIR=str(RUNTIME), MAA_AGENT_RUNS_DIR=str(RUNS),
               MAA_AGENT_ACCOUNT_DATA_DIR=str(DATA))
    for path_key in ('MAA_AGENT_SETTINGS', 'MAA_AGENT_POLICY_FILE', 'MAA_AGENT_GAME_DATA_DIR',
                     'MAA_AGENT_CONFIG_DIR', 'MAA_AGENT_DATA_DIR'):
        if env.get(path_key):
            env[path_key] = str(project_path(env[path_key]))
    return env


def executable(value, label):
    expanded = os.path.expanduser(str(value))
    path = Path(shutil.which(expanded) or expanded)
    if not path.is_file():
        raise ConfigurationError(f'{label} not found: {value}')
    return path.resolve()


def cli_environment_paths(local):
    env = os.environ.copy()
    for name in ('CONFIG', 'DATA'):
        agent_key, cli_key = f'MAA_AGENT_{name}_DIR', f'MAA_{name}_DIR'
        if env.get(agent_key):
            env[cli_key] = str(Path(env[agent_key]).expanduser().resolve())
        elif not env.get(cli_key) and local.get(agent_key):
            env[cli_key] = str(project_path(local[agent_key]))
    if not env.get('MAA_CONFIG_DIR') and (ROOT / 'config/profiles').is_dir():
        env['MAA_CONFIG_DIR'] = str(ROOT / 'config')
    return env


def cli_executable(local):
    local_cli = local.get('MAA_AGENT_CLI')
    if local_cli and ('/' in local_cli or '\\' in local_cli):
        local_cli = str(project_path(local_cli))
    path = os.environ.get('MAA_AGENT_CLI') or local_cli or shutil.which('maa')
    if not path and os.name == 'nt':
        path = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'Programs/maa-cli/maa.exe'
    if not path:
        raise ConfigurationError('MAA CLI not found; install maa-cli or set MAA_AGENT_CLI')
    return executable(path, 'MAA CLI')


def cli_directory(cli, name, env):
    try:
        output = subprocess.run([str(cli), 'dir', name], env=env, check=True,
                                capture_output=True, text=True, encoding='utf-8', timeout=10)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f'Cannot discover maa-cli {name} directory: {error}') from error
    path = output.stdout.strip()
    if not path:
        raise ValueError(f'maa dir {name} returned an empty path')
    return Path(path).expanduser().resolve()


def profile_name(value):
    if not value or Path(value).name != value or '/' in value or '\\' in value or value in ('.', '..'):
        raise ConfigurationError('MAA_AGENT_PROFILE must be a profile name, not a path')
    return value


def read_json(path):
    """Read local JSON, including files saved by Windows editors with a UTF-8 BOM."""
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def profile_source(directory, profile):
    """Match maa-cli's format precedence without running a CLI or contacting a device."""
    for ext in ('json', 'yaml', 'yml', 'toml'):
        path = directory / 'profiles' / f'{profile}.{ext}'
        if path.is_file():
            return path
    return None


def _read_profile(source):
    if source.suffix == '.json':
        return read_json(source)
    return tomllib.loads(source.read_text(encoding='utf-8-sig'))


def worker_fields(settings, *, resolve_resources=True):
    """Keep Core resource discovery lazy, but pin resolved paths for detached workers."""
    from .execution.isolation import configured
    binding = configured()
    fields: dict[str, str | None] = {'_binding': binding.fingerprint} if binding else {}
    for key in ('cli', 'data', 'adb', 'device', 'profile', 'config'):
        value = getattr(settings, key)
        fields[key] = str(value) if value is not None else None
    resources = (settings.resource_root() if resolve_resources
                 else settings.resources or settings.__dict__.get('_discovered_resources'))
    fields['resources'] = str(resources) if resources is not None else None
    return fields


def restore_worker_paths(fields):
    from .execution.isolation import check_pin
    values = fields.copy()
    check_pin(values.pop('_binding', None))
    for key in ('cli', 'data', 'adb', 'config', 'resources'):
        if values.get(key) is not None:
            values[key] = Path(values[key])
    return values


@dataclass(frozen=True)
class Settings:
    cli: Path
    data: Path
    adb: Path
    device: str
    profile: str = 'default'
    config: Path | None = None
    resources: Path | None = None

    def resource_root(self):
        if self.resources is not None:
            return self.resources
        return self._discovered_resources

    @cached_property
    def _discovered_resources(self):
        configured = option('MAA_AGENT_RESOURCE_DIR')
        return project_path(configured) if configured else cli_directory(self.cli, 'resource', self.cli_environment())

    def profile_content(self):
        if self.config is None:
            raise ValueError('A resolved profile directory is required for the Core backend')
        source = next((self.config / 'profiles' / f'{self.profile}.{ext}' for ext in ('json', 'toml')
                       if (self.config / 'profiles' / f'{self.profile}.{ext}').is_file()), None)
        if source is None:
            raise ValueError('The resolved JSON/TOML profile is required')
        return _read_profile(source)

    def cli_environment(self):
        env = child_environment()
        if self.config is not None:
            env['MAA_CONFIG_DIR'] = str(self.config)
        # maa-cli resolves state/debug separately. Preserve explicit state and
        # the platform's XDG default when no custom data directory was selected.
        if not env.get('MAA_STATE_DIR') and (os.name == 'nt' or self.data == desktop_data_dir()
                                             or env.get('MAA_DATA_DIR') or option('MAA_AGENT_DATA_DIR')):
            env['MAA_STATE_DIR'] = str(self.data)
        env['MAA_DATA_DIR'] = str(self.data)
        return env

    @classmethod
    def load(cls):
        local = local_options()
        cli = cli_executable(local)
        env = cli_environment_paths(local)
        config = (Path(env['MAA_CONFIG_DIR']).expanduser().resolve() if env.get('MAA_CONFIG_DIR')
                  else cli_directory(cli, 'config', env))
        data = (Path(env['MAA_DATA_DIR']).expanduser().resolve() if env.get('MAA_DATA_DIR')
                else cli_directory(cli, 'data', env))
        profile = profile_name(env.get('MAA_AGENT_PROFILE', local.get('MAA_AGENT_PROFILE', 'default')))
        source = profile_source(config, profile)
        if source is None:
            raise ConfigurationError(f'MAA profile not found: {config / "profiles" / profile}; create a JSON or TOML profile')
        if source.suffix in ('.yaml', '.yml'):
            raise ValueError(f'YAML profiles are not supported by Maa-Agent; convert {source} to JSON or TOML')
        content = _read_profile(source)
        if content.get('version', 1) != 1:
            raise ValueError('Unsupported profile version; use a maa-cli 0.7.x profile')
        connection = content.get('connection', {})
        preset = connection.get('preset', 'ADB').lower()
        if preset != 'adb':
            raise ValueError(f'Maa-Agent observation requires an ADB profile; preset {preset!r} is not supported')
        adb = executable(connection.get('adb_path', 'adb'), 'ADB')
        device = connection.get('address') or connection.get('device')
        if not isinstance(device, str) or not device.strip():
            raise ValueError(f'Set connection.address explicitly in {source}; use adb devices to find it')
        return cls(cli, data, adb, device.strip(), profile, config)


def write_json(path, value):
    text = json.dumps(value, ensure_ascii=False, indent=2) + '\n'
    write_bytes(path, text.replace('\n', os.linesep).encode('utf-8'))


def write_bytes(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{uuid4().hex[:8]}.tmp')
    try:
        tmp.write_bytes(content)
        deadline = time.monotonic() + 2
        while True:
            try:
                tmp.replace(path)
                return
            except PermissionError as error:
                if os.name != 'nt' or getattr(error, 'winerror', None) not in (5, 32, 33) or time.monotonic() >= deadline:
                    raise
                time.sleep(.02)
    finally:
        tmp.unlink(missing_ok=True)
