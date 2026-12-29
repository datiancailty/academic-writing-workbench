"""Five private artifacts per run. Only fixed leaf names are opened relative to pinned directories."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading

from .privacy import ROOT, is_sensitive

NAMES = {"snapshot": "snapshot.json", "prompt": "prompt.txt", "candidate": "candidate.json",
         "gates": "gates.json", "meta": "meta.json"}
IDENTIFIER = re.compile(r"[0-9a-f]{32}")
FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
STATES = {"running", "completed", "blocked", "stopped", "failed"}


class InvalidRecord(ValueError):
    pass


def _valid_id(name):
    if not isinstance(name, str) or not IDENTIFIER.fullmatch(name):
        raise InvalidRecord("invalid_id")


def _private(info, folder):
    if (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != (0o700 if folder else 0o600)
            or not (stat.S_ISDIR(info.st_mode) if folder else
                    stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
        raise InvalidRecord("unsafe_entry")


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _read(folder, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        _private(info, False)
        if info.st_size > 8 * 1024 * 1024:
            raise InvalidRecord("record_limit")
        return stream.read()


def _write(folder, name, raw):
    if len(raw) > 8 * 1024 * 1024:
        raise InvalidRecord("record_limit")
    temp = ".write-" + secrets.token_hex(12)
    mode = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(temp, mode, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as stream:
            _private(os.fstat(stream.fileno()), False)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, name, src_dir_fd=folder, dst_dir_fd=folder)
    except BaseException:
        try:
            os.unlink(temp, dir_fd=folder)
        except FileNotFoundError:
            pass
        raise


class History:
    def __init__(self, root=ROOT):
        self.root = Path(root).absolute()
        self.lock = threading.RLock()

    @contextmanager
    def _base(self, create=False):
        # Descend from the filesystem root with O_NOFOLLOW on every component.
        parent = os.open(self.root.anchor, FLAGS)
        try:
            for component in self.root.parts[1:]:
                if component in (".", ".."):
                    raise InvalidRecord("unsafe_root")
                child = os.open(component, FLAGS, dir_fd=parent)
                os.close(parent)
                parent = child
            if os.fstat(parent).st_uid != os.getuid():
                raise InvalidRecord("unsafe_root")
            if create:
                try:
                    os.mkdir("runs", 0o700, dir_fd=parent)
                except FileExistsError:
                    pass
            runs = os.open("runs", FLAGS, dir_fd=parent)
        finally:
            os.close(parent)
        try:
            _private(os.fstat(runs), True)
            yield runs
        finally:
            os.close(runs)

    @contextmanager
    def _record(self, runs, name, create=False):
        _valid_id(name)
        if create:
            os.mkdir(name, 0o700, dir_fd=runs)
        folder = os.open(name, FLAGS, dir_fd=runs)
        try:
            _private(os.fstat(folder), True)
            entries = set(os.listdir(folder))
            if entries != (set() if create else set(NAMES.values())):
                raise InvalidRecord("unexpected_entries")
            for leaf in entries:
                _private(os.stat(leaf, dir_fd=folder, follow_symlinks=False), False)
            yield folder
        finally:
            os.close(folder)

    def save(self, record, *, create=False):
        meta = dict(record["meta"])
        name = meta["run_id"]
        _valid_id(name)
        if meta.get("state") not in STATES or set(record) != set(NAMES):
            raise InvalidRecord("invalid_record")
        files = {key: (record[key].encode() if key == "prompt" else _encode(record[key]))
                 for key in NAMES if key != "meta"}
        meta["digests"] = {key: sha256(data).hexdigest() for key, data in files.items()}
        files["meta"] = _encode(meta)
        if any(is_sensitive(data.decode()) for data in files.values()):
            raise InvalidRecord("unsafe_record")
        with self.lock, self._base(create=create) as base, self._record(base, name, create) as folder:
            # Publish metadata last. A torn update can never be read as a completed run.
            for key, data in files.items():
                if create or key not in {"snapshot", "prompt"}:
                    _write(folder, NAMES[key], data)
                elif _read(folder, NAMES[key]) != data:
                    raise InvalidRecord("snapshot_changed")

    @staticmethod
    def _meta(folder, name):
        raw = _read(folder, NAMES["meta"]).decode()
        meta = json.loads(raw)
        if (not isinstance(meta, dict) or meta.get("run_id") != name or meta.get("state") not in STATES
                or is_sensitive(raw)):
            raise InvalidRecord("invalid_metadata")
        return meta

    def get(self, name):
        with self.lock, self._base() as base, self._record(base, name) as folder:
            meta = self._meta(folder, name)
            record = {"meta": meta}
            for key, leaf in NAMES.items():
                if key == "meta":
                    continue
                raw = _read(folder, leaf)
                if meta["digests"].get(key) != sha256(raw).hexdigest() or is_sensitive(raw.decode()):
                    raise InvalidRecord("record_changed")
                record[key] = raw.decode() if key == "prompt" else json.loads(raw)
            return record

    def list(self):
        keys = ("run_id", "task", "engine", "state", "started_at", "elapsed_ms")
        items = []
        try:
            with self.lock, self._base() as base:
                for name in os.listdir(base):
                    if not IDENTIFIER.fullmatch(name):
                        continue
                    try:
                        with self._record(base, name) as folder:
                            meta = self._meta(folder, name)
                        items.append({k: meta[k] for k in keys})
                    except (KeyError, ValueError, OSError, TypeError):
                        continue
        except FileNotFoundError:
            return []
        return sorted(items, key=lambda row: str(row["started_at"]), reverse=True)

    def delete(self, name):
        with self.lock, self._base() as base, self._record(base, name) as folder:
            if not os.path.samestat(os.fstat(folder), os.stat(name, dir_fd=base, follow_symlinks=False)):
                raise InvalidRecord("record_changed")
            for leaf in NAMES.values():
                os.unlink(leaf, dir_fd=folder)
            os.rmdir(name, dir_fd=base)
