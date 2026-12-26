"""core/export_media.py — the photo files of the owner data archive (#431, ADR-0051).

Rows keep photos as addresses in the file storage; with `--media` the archive also carries the originals, so a lost storage
account does not lose the pictures. Files are collected into a cache directory first (one file per stored photo, named by
a hash of its address) and streamed from there into the archive: an upload never overwrites a stored file, so a file already
in the cache under an address is not fetched again. Nothing here keeps more than one chunk of a file in memory.

Addresses, ids and file names are private (photos of clients among them): they go into the archive only, never into a log,
an alert or an answer.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from typing import IO, Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from sqlalchemy import text

from core import client_object_photos, cloudinary_client

logger = logging.getLogger("core.export_media")

# Every column of this database that points at a photo: (table, column) → (domain, form). `url`: one address;
# `lines`: the «URL | note» lines of core/client_object_photos.py. The Atelier lists its own (module export, `photos`).
PHOTO_COLUMNS: Dict[Tuple[str, str], Tuple[str, str]] = {
    ("cats", "photo_url"): ("cats", "url"),
    ("clients", "photo_url"): ("arcana", "url"),
    ("clients", "object_photos"): ("arcana", "lines"),
    ("rituals", "photo_url"): ("arcana", "url"),
    ("sessions", "photo_url"): ("arcana", "url"),
}
# A column with such a name must be in PHOTO_COLUMNS: an export with files refuses to run otherwise, and a test fails.
PHOTO_NAME = re.compile(r"photo|image|picture|avatar|media|public_id", re.I)

MEDIA_DIR = "media/"
RESERVE_BYTES = 1024 * 1024 * 1024        # stays free on the disk whatever the export does
GUESS_BYTES = 3 * 1024 * 1024             # one photo not fetched yet, for the check before the first download
CHUNK = 1024 * 1024
_CACHE_NAME = re.compile(r"^[0-9a-f]{64}(\.json|\.partial)?$")
_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/heic": "heic", "image/gif": "gif"}


class NoSpace(RuntimeError):
    pass


@dataclass
class Ref:
    domain: str
    ref: str                              # the address (Nexus) or the storage id (Atelier)
    table: str
    row: int


@dataclass
class Media:
    cache: str
    files: List[Dict[str, Any]] = field(default_factory=list)      # manifest entries, each with its cache file in `_source`
    missing: List[Dict[str, Any]] = field(default_factory=list)


def unclassified(schema) -> List[str]:
    return sorted(f"{t.name}.{c.name}" for t in schema.values() for c in t.columns
                  if PHOTO_NAME.search(c.name) and (t.name, c.name) not in PHOTO_COLUMNS)


def addresses(value: Optional[str], form: str) -> List[str]:
    if not (value or "").strip():
        return []
    if form == "lines":
        return [item["url"] for item in client_object_photos.parse(value)]
    return [value.strip()]


def collect(conn, user_id: str, where: Callable[[str], str]) -> List[Ref]:
    """The photos of the owner's rows. `where(table)` is the owner's scope with :uid (core.data_export.scope_sql)."""
    refs: List[Ref] = []
    for (table, column), (domain, form) in sorted(PHOTO_COLUMNS.items()):
        sql = f'SELECT id, "{column}" FROM "{table}" WHERE {where(table)} AND "{column}" IS NOT NULL ORDER BY id'
        for row_id, value in conn.execute(text(sql), {"uid": user_id}):
            refs += [Ref(domain, address, table, row_id) for address in addresses(value, form)]
    return refs


def _name(address: str) -> str:
    """The storage id of a photo as a path inside the archive, without an extension."""
    path = urlsplit(address).path if "://" in address else address
    if "/upload/" in path:
        path = re.sub(r"^v\d+/", "", path.split("/upload/", 1)[1])
    stem, dot, ext = path.rpartition(".")
    if dot and len(ext) <= 5 and "/" not in ext:
        path = stem
    parts = [re.sub(r"[^A-Za-z0-9._-]", "_", p) for p in path.split("/")]
    return "/".join(p for p in parts if p.strip(".")) or hashlib.sha256(address.encode()).hexdigest()[:32]


def _hash(path: str) -> Tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _cached(cache: str, key: str) -> Optional[Dict[str, Any]]:
    try:
        with open(os.path.join(cache, key + ".json"), encoding="utf-8") as f:
            meta = json.load(f)
        return meta if _hash(os.path.join(cache, key)) == (meta["sha256"], meta["size"]) else None
    except (OSError, ValueError, KeyError):
        return None


def need_space(directory: str, more: int) -> None:
    free = shutil.disk_usage(directory).free
    if free < more + RESERVE_BYTES:
        raise NoSpace(f"not enough free disk space: {(more + RESERVE_BYTES) // 2**20} MB needed "
                      f"({RESERVE_BYTES // 2**20} MB of it stay free), {free // 2**20} MB free")


class _Guarded:
    """A cache file that refuses to grow into the reserve."""

    def __init__(self, f: IO[bytes], directory: str):
        self.f, self.directory, self.unchecked = f, directory, 0

    def write(self, chunk: bytes) -> int:
        self.unchecked += len(chunk)
        if self.unchecked >= 8 * CHUNK:
            need_space(self.directory, self.unchecked)
            self.unchecked = 0
        return self.f.write(chunk)

    def seek(self, *a):
        return self.f.seek(*a)

    def truncate(self, *a):
        return self.f.truncate(*a)


Fetch = Callable[[Ref, IO[bytes]], str]           # writes the original into the sink → its content type


def fetch_stored(ref: Ref, sink: IO[bytes]) -> str:
    return cloudinary_client.download(ref.ref, sink)


def gather(refs: List[Ref], cache: str, fetchers: Dict[str, Fetch]) -> Media:
    """Every photo into the cache → what goes into the archive and what could not be read. A photo that fails is listed
    as missing; only a full disk stops the export."""
    os.makedirs(cache, mode=0o700, exist_ok=True)
    by_photo: Dict[Tuple[str, str], List[Ref]] = {}
    for ref in refs:
        by_photo.setdefault((ref.domain, ref.ref), []).append(ref)
    keys = {photo: hashlib.sha256("\n".join(photo).encode()).hexdigest() for photo in by_photo}
    known = {photo: _cached(cache, key) for photo, key in keys.items()}
    unfetched = sum(1 for meta in known.values() if meta is None)
    need_space(cache, unfetched * GUESS_BYTES)

    out = Media(cache)
    taken: Dict[str, int] = {}
    for photo, same in by_photo.items():
        domain, address = photo
        key, meta = keys[photo], known[photo]
        source = os.path.join(cache, key)
        if meta is None:
            partial = source + ".partial"
            try:
                need_space(cache, GUESS_BYTES)
                with open(partial, "w+b") as f:
                    os.chmod(partial, 0o600)
                    content_type = fetchers[domain](same[0], _Guarded(f, cache))
                sha256, size = _hash(partial)
                meta = {"sha256": sha256, "size": size, "ext": _TYPES.get(content_type.split(";")[0].strip(), "bin")}
                os.replace(partial, source)
                with open(source + ".json", "w", encoding="utf-8") as f:
                    os.chmod(source + ".json", 0o600)
                    json.dump(meta, f)
            except NoSpace:
                raise
            except OSError as e:
                if e.errno == 28:                                    # the disk filled under us
                    raise NoSpace("not enough free disk space while downloading the photos") from None
                out.missing += _missing(same, type(e).__name__)
                continue
            except cloudinary_client.Unreadable as e:
                out.missing += _missing(same, str(e))
                continue
            except Exception as e:  # noqa: BLE001 — one photo must not sink the export; the type only
                logger.warning("export: a photo could not be read: %s", type(e).__name__)
                out.missing += _missing(same, type(e).__name__)
                continue
            finally:
                if os.path.exists(partial):
                    os.remove(partial)
        path = f"{MEDIA_DIR}{domain}/{_name(address)}"
        taken[path] = taken.get(path, 0) + 1
        if taken[path] > 1:
            path += f"-{taken[path]}"
        out.files.append({"path": f"{path}.{meta['ext']}", "domain": domain, "id": address, "size": meta["size"],
                          "sha256": meta["sha256"], "rows": [{"table": r.table, "row": r.row} for r in same],
                          "_source": source})
    return out


def _missing(refs: List[Ref], reason: str) -> List[Dict[str, Any]]:
    return [{"domain": r.domain, "table": r.table, "row": r.row, "id": r.ref, "reason": reason} for r in refs]


def forget_unused(media: Media) -> None:
    """Drop cached photos no row points at any more: a deleted photo must not live on in the cache. A photo that could
    not be read this time keeps what the cache has."""
    used = {os.path.basename(f["_source"]) for f in media.files}
    used |= {hashlib.sha256(f"{m['domain']}\n{m['id']}".encode()).hexdigest() for m in media.missing}
    for name in os.listdir(media.cache):
        if _CACHE_NAME.match(name) and name.split(".")[0] not in used:
            os.remove(os.path.join(media.cache, name))


def summary(media: Media) -> Dict[str, Any]:
    """Numbers only: per domain how many files and bytes, and how many rows have no file."""
    domains: Dict[str, Dict[str, int]] = {}
    for f in media.files:
        d = domains.setdefault(f["domain"], {"files": 0, "bytes": 0})
        d["files"] += 1
        d["bytes"] += f["size"]
    return {"domains": domains, "missing": len({(m["domain"], m["id"]) for m in media.missing})}      # photos, not rows


# ── restore ───────────────────────────────────────────────────────────────────

def upload_back(engine, manifest: Dict[str, Any], directory: str, upload: Callable[[bytes, str, str], Optional[str]]) -> Tuple[int, int]:
    """After a restore: the extracted files into the file storage, the rows of this database pointed at the new addresses
    → (files uploaded, files not uploaded; their rows keep the old address). A file no row asks for by its old address
    any more is passed over, so a run that broke off can be repeated. The Atelier's files are not uploaded here: its rows
    live in its own database."""
    done = failed = 0
    for entry in (manifest.get("media") or {}).get("files", []):
        columns = [(table, column) for table, column in PHOTO_COLUMNS
                   if any(r["table"] == table for r in entry["rows"])]
        if not columns:
            continue
        with engine.connect() as conn:
            waiting = any(conn.execute(text(f'SELECT 1 FROM "{table}" WHERE id = :id AND strpos("{column}", :old) > 0'),
                                       {"id": row["row"], "old": entry["id"]}).first()
                          for row in entry["rows"] for table, column in columns if table == row["table"])
        if not waiting:
            continue
        folder = os.path.dirname(entry["path"].split("/", 2)[2]) or entry["domain"]
        with open(os.path.join(directory, entry["path"]), "rb") as f:
            address = upload(f.read(), os.path.basename(entry["path"]), folder)
        if not address:
            failed += 1
            continue
        with engine.begin() as conn:
            for row in entry["rows"]:
                for table, column in columns:
                    if table == row["table"]:
                        conn.execute(text(f'UPDATE "{table}" SET "{column}" = replace("{column}", :old, :new) WHERE id = :id'),
                                     {"old": entry["id"], "new": address, "id": row["row"]})
        done += 1
    return done, failed
