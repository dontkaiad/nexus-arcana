"""tests/test_export_media.py — photo files in the owner data archive (#431, ADR-0051). A real test database, the file
storage is a transport stub, the Atelier is the fake; all pictures are made up."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import shutil
import tarfile
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text

from core import atelier, cloudinary_client, data_export as de, export_media
from core.atelier.api import ApiAtelier
from core.db import get_engine
from scripts import export_all, import_all
from tests._atelier_fake import READ, WRITE, FakeAtelier
from tests.test_data_export import OTHER, OWNER, ROOT, empty_db, files, scratch_url, seeded  # noqa: F401

BASE = "https://res.cloudinary.com/cloud-a/image/upload/v1/"


def url(name: str) -> str:
    return BASE + name + ".jpg"


def picture(name: str) -> bytes:
    return b"\xff\xd8" + name.encode() * 3000


@pytest.fixture()
def storage(monkeypatch):
    """The file storage behind the addresses: `gone` answer 404, every request is remembered."""
    fake = SimpleNamespace(seen=[], gone=set(), status=404)
    real = httpx.Client

    def answer(request):
        address = str(request.url)
        fake.seen.append(address)
        name = address.removeprefix(BASE).removesuffix(".jpg")
        if name in fake.gone:
            return httpx.Response(fake.status)
        return httpx.Response(200, content=picture(name), headers={"content-type": "image/jpeg"})

    monkeypatch.setattr(cloudinary_client.httpx, "Client",
                        lambda **kw: real(**{**kw, "transport": kw.get("transport") or httpx.MockTransport(answer)}))
    monkeypatch.setattr(cloudinary_client.time, "sleep", lambda s: None)
    return fake


@pytest.fixture()
def wardrobe(seeded):  # noqa: F811
    """Photos on the rows of both owners, and two on the Atelier's side."""
    mine, theirs = seeded
    fake = FakeAtelier()
    fake.photos = [{"id": "obraz/coat", "table": "obraz_items", "row": 1}, {"id": "obraz/lost", "table": "obraz_items", "row": 2}]
    fake.photo_files = {"obraz/coat": b"\x89PNG" + b"coat" * 500}
    atelier.set_gateway(ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=fake.transport))
    with get_engine().begin() as c:
        def put(table, column, row, value):
            c.execute(text(f"UPDATE {table} SET {column} = :v WHERE id = :id"), {"v": value, "id": row})
        for ids, who in ((mine, "mine"), (theirs, "theirs")):
            put("cats", "photo_url", ids["tucha"], url(f"cats/{who}"))
            put("clients", "photo_url", ids["c1"], url(f"arcana-clients/{who}"))
            put("clients", "object_photos", ids["c1"], f"{url(f'arcana-client-objects/{who}')} | кольцо")
            put("rituals", "photo_url", ids["r1"], url(f"arcana-rituals/{who}"))
            put("sessions", "photo_url", ids["session"], url(f"arcana-clients/{who}"))     # the same file twice
    return SimpleNamespace(mine=mine, fake=fake)


def export(tmp_path, engine=None):
    buf = io.BytesIO()
    out = de.export_archive(engine or get_engine(), OWNER, buf, media_cache=str(tmp_path / "cache"))
    return buf.getvalue(), out


def manifest(blob):
    return json.loads(files(blob)["manifest.json"])


def test_every_photo_column_of_the_schema_is_classified():
    with get_engine().connect() as c:
        schema = de.load_schema(c)
    assert export_media.unclassified(schema) == []
    for table, column in export_media.PHOTO_COLUMNS:
        assert column in [col.name for col in schema[table].columns], (table, column)


def test_an_unclassified_photo_column_stops_the_export(wardrobe, storage, tmp_path, monkeypatch):
    monkeypatch.delitem(export_media.PHOTO_COLUMNS, ("cats", "photo_url"))
    with pytest.raises(de.ExportError, match="cats.photo_url"):
        export(tmp_path)
    assert storage.seen == []


def test_the_archive_holds_the_originals_with_their_hashes(wardrobe, storage, tmp_path):
    blob, out = export(tmp_path)
    inside, media = files(blob), manifest(blob)["media"]
    assert {f["path"] for f in media["files"]} == {
        "media/cats/cats/mine.jpg", "media/arcana/arcana-clients/mine.jpg", "media/arcana/arcana-client-objects/mine.jpg",
        "media/arcana/arcana-rituals/mine.jpg", "media/atelier/obraz/coat.png"}
    for f in media["files"]:
        assert hashlib.sha256(inside[f["path"]]).hexdigest() == f["sha256"] and len(inside[f["path"]]) == f["size"]
    assert inside["media/cats/cats/mine.jpg"] == picture("cats/mine")
    twice, = [f for f in media["files"] if f["path"] == "media/arcana/arcana-clients/mine.jpg"]
    assert {r["table"] for r in twice["rows"]} == {"clients", "sessions"}
    assert media["missing"] == [{"domain": "atelier", "table": "obraz_items", "row": 2, "id": "obraz/lost",
                                 "reason": "status_404"}]
    assert not any("theirs" in address for address in storage.seen)
    assert len(storage.seen) == 4 and out["media"]["missing"] == 1 and out["media"]["domains"]["arcana"]["files"] == 3


def test_a_lost_photo_of_the_storage_is_listed_and_the_rest_is_exported(wardrobe, storage, tmp_path):
    storage.gone, storage.status = {"cats/mine"}, 500
    blob, _ = export(tmp_path)
    missing = manifest(blob)["media"]["missing"]
    assert ("cats", "status_500") in {(m["domain"], m["reason"]) for m in missing}
    assert len(manifest(blob)["media"]["files"]) == 4
    assert sum("cats/mine" in a for a in storage.seen) == 3


def test_a_second_export_reads_only_what_changed(wardrobe, storage, tmp_path):
    first, _ = export(tmp_path)
    storage.seen.clear()
    wardrobe.fake.calls.clear()
    second, _ = export(tmp_path)
    assert storage.seen == [] and wardrobe.fake.calls.count("/export/photo") == 1      # only the one that was missing
    assert manifest(second)["media"]["files"] == manifest(first)["media"]["files"]
    cache, = (tmp_path / "cache").iterdir()
    cat = cache / hashlib.sha256(f"cats\n{url('cats/mine')}".encode()).hexdigest()
    cat.write_bytes(b"damaged")
    export(tmp_path)
    assert storage.seen == [url("cats/mine")] and cat.read_bytes() == picture("cats/mine")
    with get_engine().begin() as c:                                    # a deleted photo does not live on in the cache
        c.execute(text("UPDATE cats SET photo_url = NULL WHERE id = :i"), {"i": wardrobe.mine["tucha"]})
    export(tmp_path)
    assert not cat.exists()
    assert all(p.stat().st_mode & 0o077 == 0 for p in cache.iterdir())


def test_without_media_nothing_is_read_from_the_storage(wardrobe, storage):
    buf = io.BytesIO()
    de.export_archive(get_engine(), OWNER, buf)
    assert storage.seen == [] and "/export/photo" not in wardrobe.fake.calls
    assert "media" not in manifest(buf.getvalue()) and not any(n.startswith("media/") for n in files(buf.getvalue()))


def test_too_little_disk_space_is_an_error_before_anything_is_written(wardrobe, storage, tmp_path, monkeypatch):
    monkeypatch.setattr(export_media.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**10, 10**10 - 10**8, 10**8))
    buf = io.BytesIO()
    with pytest.raises(de.ExportError, match="not enough free disk space"):
        de.export_archive(get_engine(), OWNER, buf, media_cache=str(tmp_path / "cache"))
    assert buf.getvalue() == b"" and storage.seen == []


def test_a_restore_into_an_empty_database_brings_the_files_back(wardrobe, storage, empty_db, tmp_path):  # noqa: F811
    blob, _ = export(tmp_path)
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(blob)
    de.import_archive(empty_db, str(archive))
    assert de.extract_media(str(archive), str(tmp_path / "out")) == 5
    for f in manifest(blob)["media"]["files"]:
        assert hashlib.sha256((tmp_path / "out" / f["path"]).read_bytes()).hexdigest() == f["sha256"]

    uploaded = []

    def upload(content, filename, folder):
        uploaded.append((folder, hashlib.sha256(content).hexdigest()))
        return f"https://new.example.invalid/{folder}/{filename}"
    assert export_media.upload_back(empty_db, manifest(blob), str(tmp_path / "out"), upload) == (4, 0)
    assert sorted(folder for folder, _ in uploaded) == ["arcana-client-objects", "arcana-clients", "arcana-rituals", "cats"]
    with empty_db.connect() as c:
        row = c.execute(text("SELECT photo_url, object_photos FROM clients WHERE id = :i"), {"i": wardrobe.mine["c1"]}).one()
        session = c.execute(text("SELECT photo_url FROM sessions WHERE id = :i"), {"i": wardrobe.mine["session"]}).scalar()
    assert row.photo_url == session == "https://new.example.invalid/arcana-clients/mine.jpg"
    assert row.object_photos == "https://new.example.invalid/arcana-client-objects/mine.jpg | кольцо"
    assert export_media.upload_back(empty_db, manifest(blob), str(tmp_path / "out"), upload) == (0, 0)   # nothing twice


def test_a_damaged_photo_in_the_archive_is_noticed(wardrobe, storage, tmp_path):
    blob, _ = export(tmp_path)
    out = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as src, tarfile.open(fileobj=out, mode="w:gz") as dst:
        for m in src:
            body = src.extractfile(m).read()
            if m.name.endswith("cats/mine.jpg"):
                body = body[:-1] + b"?"
            dst.addfile(m, io.BytesIO(body))
    out.seek(0)
    with pytest.raises(de.ArchiveImportError, match="1 photo file") as e:
        de.read_archive(out)
    assert "mine" not in str(e.value)


def test_the_script_tells_of_missing_photos_with_a_number_only(wardrobe, storage, tmp_path, monkeypatch, capsys, caplog):
    sent = []

    async def alert(*args, **kwargs):
        sent.append(" ".join(args))
    monkeypatch.setattr("core.ops_alert.send_alert", alert)
    storage.gone = {"arcana-clients/mine"}
    archive = tmp_path / "a.tar.gz"
    caplog.set_level(logging.DEBUG)
    code = export_all.main(["--user-id", OWNER, "--out", str(archive), "--media", "--media-cache", str(tmp_path / "c"),
                            "--database-url", get_engine().url.render_as_string(hide_password=False)])
    assert code == export_all.MISSING_EXIT and archive.exists()
    assert len(sent) == 1 and "Не прочитано фото: 2." in sent[0]           # files, not rows: the client's photo is on two of them
    said = capsys.readouterr()
    ours = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("sqlalchemy"))
    for private in ("res.cloudinary", "arcana-clients", "obraz/lost", "Игорь"):
        assert private not in said.out + said.err + sent[0] + ours


def test_the_scripts_keep_photos_out_of_the_repository(seeded, tmp_path, capsys):  # noqa: F811
    db = get_engine().url.render_as_string(hide_password=False)
    assert export_all.main(["--user-id", OWNER, "--out", str(tmp_path / "a.tar.gz"), "--media", "--media-cache",
                            f"{ROOT}/cache", "--database-url", db]) == 2
    assert import_all.main(["a.tar.gz", "--database-url", db, "--media-dir", f"{ROOT}/photos"]) == 2
    assert import_all.main(["a.tar.gz", "--database-url", db, "--media-upload"]) == 2


@pytest.mark.parametrize("address", ["http://res.cloudinary.com/a.jpg", "https://example.invalid/a.jpg",
                                     "https://res.cloudinary.com.example.invalid/a.jpg", "file:///etc/passwd"])
def test_only_the_storage_is_opened(storage, address):
    with pytest.raises(cloudinary_client.Unreadable, match="foreign_address"):
        cloudinary_client.download(address, io.BytesIO())
    assert storage.seen == []


def test_a_file_over_the_cap_is_not_read(storage):
    with pytest.raises(cloudinary_client.Unreadable, match="too_large"):
        cloudinary_client.download(url("cats/mine"), io.BytesIO(), max_bytes=10)


def test_an_atelier_without_the_list_of_photos_is_an_error(wardrobe, storage, tmp_path, monkeypatch):
    monkeypatch.setattr(ApiAtelier, "export_extra", lambda self, user_id: {"module": "atelier", "tables": {}})
    with pytest.raises(de.ExportError, match="does not list its photos"):
        export(tmp_path)


def test_bytes_that_do_not_match_the_hash_are_not_taken(wardrobe, tmp_path):
    def answer(request):
        return httpx.Response(200, content=b"other", headers={"x-photo-sha256": "0" * 64})
    gateway = ApiAtelier("http://atelier.test", READ, WRITE, OWNER, transport=httpx.MockTransport(answer))
    with pytest.raises(atelier.AtelierRejected, match="hash_mismatch"):
        gateway.export_photo(OWNER, "obraz/coat", io.BytesIO())
    with pytest.raises(atelier.AtelierRejected, match="not_the_owner"):
        gateway.export_photo(OTHER, "obraz/coat", io.BytesIO())


def test_a_failed_upload_can_be_repeated_without_a_new_import(wardrobe, storage, scratch_url, empty_db, tmp_path,  # noqa: F811
                                                              monkeypatch, capsys):
    blob, _ = export(tmp_path)
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(blob)
    args = [str(archive), "--database-url", scratch_url, "--media-dir", str(tmp_path / "out")]
    monkeypatch.setenv("CLOUDINARY_URL", "")
    for name in ("CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET"):
        monkeypatch.delenv(name, raising=False)
    assert import_all.main([*args, "--media-upload"]) == 2            # before anything is imported
    monkeypatch.setenv("CLOUDINARY_URL", "cloudinary://key-a:secret-a@cloud-a")
    monkeypatch.setattr(import_all, "_upload", lambda content, filename, folder: None)
    assert import_all.main([*args, "--media-upload"]) == 1
    monkeypatch.setattr(import_all, "_upload", lambda content, filename, folder: f"https://new.example.invalid/{filename}")
    capsys.readouterr()
    assert import_all.main([*args, "--upload-only"]) == 0
    assert "photos uploaded: 4" in capsys.readouterr().err
