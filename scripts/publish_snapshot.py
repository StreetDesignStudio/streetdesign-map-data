"""Publish the exact approved Street Design Studio snapshot using this repo's token.

The package is downloaded without authentication. Its signed URL stays in an
environment variable and is never printed, committed, or passed to git.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

REPOSITORY = "StreetDesignStudio/streetdesign-map-data"
REPOSITORY_ID = 1478372152
BASE = "https://streetdesignstudio.github.io/streetdesign-map-data/"
SOURCE_COMMIT = "7b680bb098e304ff0e2511553c8ae3b39e8ec2b1"
SNAPSHOT = "data/snapshot-20261130.json"
RECEIPT = "data/publication-verified-20261130.json"
MAX_PACKAGE_BYTES = 650_000_000
CHUNK = 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fail(message):
    raise RuntimeError(message)


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_at(path):
    raw = path.read_bytes()
    manifest = json.loads(raw)
    assert manifest["schema"] == "sds.map-snapshot.v1"
    assert manifest["sourceCommit"] == SOURCE_COMMIT
    assert manifest["destinationRepository"] == REPOSITORY
    assert manifest["publicBase"].rstrip("/") + "/" == BASE
    rows = manifest["files"]
    assert len(rows) == 71 and len({r["path"] for r in rows}) == 71
    assert sum(r["bytes"] for r in rows) == 374213565
    assert sum(r["path"].endswith(".pmtiles") for r in rows) == 43
    for row in rows:
        relative = PurePosixPath(row["path"])
        assert not relative.is_absolute() and ".." not in relative.parts
        assert row["path"].startswith("data/")
        assert 0 < row["bytes"] < 100_000_000
        assert re.fullmatch(r"[0-9a-f]{64}", row["sha256"])
        assert re.fullmatch(r"[0-9a-f]{40}", row["gitBlobSha"])
    return manifest, raw


def verify_one(path, row):
    assert path.is_file() and not path.is_symlink(), row["path"]
    assert path.stat().st_size == row["bytes"], (row["path"], "size")
    sha = hashlib.sha256()
    git_sha = hashlib.sha1(f"blob {row['bytes']}\0".encode())
    with path.open("rb") as stream:
        header = stream.read(127)
        stream.seek(0)
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            sha.update(chunk)
            git_sha.update(chunk)
    assert sha.hexdigest() == row["sha256"], (row["path"], "SHA-256")
    assert git_sha.hexdigest() == row["gitBlobSha"], (row["path"], "Git blob SHA")
    if path.suffix == ".pmtiles":
        assert header[:8] == b"PMTiles\x03", (row["path"], "PMTiles v3")
        for offset_at, length_at in ((8, 16), (24, 32), (40, 48), (56, 64)):
            offset = struct.unpack_from("<Q", header, offset_at)[0]
            length = struct.unpack_from("<Q", header, length_at)[0]
            assert offset + length <= row["bytes"], (row["path"], "section bounds")
    elif path.suffix == ".json":
        json.loads(path.read_bytes())


def verify_snapshot(root, manifest):
    for row in manifest["files"]:
        verify_one(root / row["path"], row)
    registry = json.loads((root / "data/layers.json").read_bytes())
    index = json.loads((root / "data/layers/index.json").read_bytes())
    ids = {r["id"] for r in registry["layers"]}
    assert len(ids) == 22 and ids == set(index)
    assert sum(r["count"] for r in index.values()) == 292045
    for key, row in index.items():
        assert row["tiles"] == f"data/layers/{key}.pmtiles"
        assert (root / row["tiles"]).is_file()
    print("Verified all 71 files (374,213,565 bytes), 43 PMTiles and 22 street layers.", flush=True)


def validate_package_url(value):
    parsed = urllib.parse.urlsplit(value)
    assert parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password
    host = parsed.hostname.lower()
    allowed = (host == "chatgpt.com" or host.endswith(".blob.core.windows.net")
               or host.endswith(".amazonaws.com") or host.endswith(".oaiusercontent.com"))
    assert allowed, "Package must use an approved HTTPS artifact host"
    return value


def download_package(destination):
    url = validate_package_url(os.environ["SNAPSHOT_PACKAGE_URL"])
    expected = os.environ["SNAPSHOT_PACKAGE_SHA256"].lower()
    assert re.fullmatch(r"[0-9a-f]{64}", expected), "Invalid package SHA-256"
    opener = urllib.request.build_opener(NoRedirect)
    for _ in range(6):
        request = urllib.request.Request(url, headers={"User-Agent": "StreetDesignStudio-snapshot/1.0"})
        try:
            response = opener.open(request, timeout=45)
            break
        except urllib.error.HTTPError as error:
            if error.code not in (301, 302, 303, 307, 308):
                fail(f"Package download HTTP {error.code}; URL withheld")
            url = validate_package_url(urllib.parse.urljoin(url, error.headers["Location"]))
        except Exception:
            fail("Package download failed; URL withheld")
    else:
        fail("Too many package redirects")
    digest, total = hashlib.sha256(), 0
    with response, destination.open("xb") as target:
        assert response.status == 200, "Unexpected package HTTP status"
        while chunk := response.read(CHUNK):
            total += len(chunk)
            assert total <= MAX_PACKAGE_BYTES, "Package exceeds size bound"
            target.write(chunk)
            digest.update(chunk)
    assert digest.hexdigest() == expected, "Package checksum does not match supplied pin"
    print(f"Downloaded and verified package: {total:,} bytes, SHA-256 {expected}.", flush=True)


def relative_name(name):
    relative = PurePosixPath(name)
    assert not relative.is_absolute() and ".." not in relative.parts
    return str(relative)


def extract_package(package, destination, manifest):
    expected = {row["path"]: row for row in manifest["files"]}
    seen = set()

    def accept(name, size, source):
        key = relative_name(name)
        if key not in expected:
            return
        assert key not in seen, (key, "duplicate archive entry")
        assert size == expected[key]["bytes"], (key, "archive size")
        path = destination / key
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as target:
            shutil.copyfileobj(source, target, CHUNK)
        verify_one(path, expected[key])
        seen.add(key)

    def read_tar(stream):
        with tarfile.open(fileobj=stream, mode="r|*") as archive:
            for member in archive:
                key = relative_name(member.name)
                if key not in expected:
                    continue
                assert member.isfile() and not member.issym() and not member.islnk(), key
                source = archive.extractfile(member)
                assert source is not None
                with source:
                    accept(key, member.size, source)

    if zipfile.is_zipfile(package):
        with zipfile.ZipFile(package) as archive:
            names = archive.namelist()
            if names == ["artifact.tar"]:
                with archive.open("artifact.tar") as stream:
                    read_tar(stream)
            else:
                for entry in archive.infolist():
                    key = relative_name(entry.filename)
                    if key not in expected:
                        continue
                    assert not entry.is_dir() and ((entry.external_attr >> 16) & 0o170000) != 0o120000
                    with archive.open(entry) as stream:
                        accept(key, entry.file_size, stream)
    else:
        with package.open("rb") as stream:
            read_tar(stream)
    assert seen == set(expected), f"Missing allowlisted paths: {sorted(set(expected) - seen)}"
    verify_snapshot(destination, manifest)


def command(*args, cwd):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
    if result.returncode:
        # Commands never contain credentials or the package URL.
        fail(f"Command failed ({args[0]} {args[1]}): {result.stderr[-3000:]}")
    return result.stdout.strip()


def api(path, method="GET", data=None):
    assert path.startswith(f"/repos/{REPOSITORY}"), "Unexpected API repository"
    token = os.environ["GH_TOKEN"]
    request = urllib.request.Request("https://api.github.com" + path, method=method,
        headers={"Accept": "application/vnd.github+json", "Authorization": "Bearer " + token,
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "StreetDesignStudio-snapshot/1.0"},
        data=None if data is None else json.dumps(data).encode())
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
            body = response.read(2 * CHUNK)
            return response.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as error:
        return error.code, {}
    except Exception:
        fail("GitHub API request failed; authentication details withheld")


def check_pages():
    assert os.environ.get("GITHUB_REPOSITORY", REPOSITORY) == REPOSITORY
    status, repo = api(f"/repos/{REPOSITORY}")
    assert status == 200 and repo["id"] == REPOSITORY_ID and not repo["private"]
    status, pages = api(f"/repos/{REPOSITORY}/pages")
    assert status == 200, f"Pages configuration read failed: HTTP {status}"
    assert pages.get("source") == {"branch": "gh-pages", "path": "/"}, "Unexpected Pages source"
    assert pages.get("build_type") == "legacy", "Expected configured gh-pages branch publishing"
    assert pages["html_url"].rstrip("/") + "/" == BASE
    print("Confirmed public repository and gh-pages Pages source.", flush=True)


def install_exact(path, content):
    if path.exists():
        assert path.is_file() and not path.is_symlink()
        assert path.read_bytes() == content, f"Existing immutable snapshot differs: {path.name}"
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def prepare_checkout(checkout):
    assert not command("git", "status", "--porcelain", cwd=checkout), "Publishing checkout is not clean"
    branch = command("git", "branch", "--show-current", cwd=checkout)
    assert branch == "gh-pages", f"Unexpected branch: {branch}"
    remote = command("git", "remote", "get-url", "origin", cwd=checkout)
    assert remote.rstrip("/").removesuffix(".git") == "https://github.com/" + REPOSITORY
    command("git", "config", "user.name", "github-actions[bot]", cwd=checkout)
    command("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com", cwd=checkout)


def commit_and_push(checkout, paths, message):
    command("git", "add", "--", *paths, cwd=checkout)
    staged = set(command("git", "diff", "--cached", "--name-only", cwd=checkout).splitlines())
    assert staged <= set(paths), "Unexpected staged paths"
    if staged:
        command("git", "commit", "-m", message, cwd=checkout)
        command("git", "push", "origin", "HEAD:refs/heads/gh-pages", cwd=checkout)
    sha = command("git", "rev-parse", "HEAD", cwd=checkout)
    print(f"Preserved snapshot on gh-pages commit {sha}; no force push.", flush=True)
    status, _ = api(f"/repos/{REPOSITORY}/pages/builds", "POST", {})
    assert status in (201, 409), f"Explicit Pages build request failed: HTTP {status}"
    print(f"Requested explicit Pages build (HTTP {status}).", flush=True)
    return sha


def public_get(path, maximum, byte_range=None):
    headers = {"Accept-Encoding": "identity", "Origin": "https://streetdesignstudio.github.io",
               "User-Agent": "StreetDesignStudio-data-verification/1.0"}
    if byte_range:
        headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
    with urllib.request.urlopen(urllib.request.Request(BASE + path, headers=headers), timeout=25) as response:
        return response.status, response.headers, response.read(maximum)


def wait_for_public(path, expected_sha, maximum, seconds=600):
    deadline = time.monotonic() + seconds
    attempts = 0
    while time.monotonic() < deadline:
        attempts += 1
        try:
            status, _, content = public_get(path, maximum)
            if status == 200 and hashlib.sha256(content).hexdigest() == expected_sha:
                print(f"Public snapshot available after {attempts} probe(s).", flush=True)
                return
        except Exception:
            pass
        if attempts % 3 == 1:
            print("Waiting for the public Pages snapshot…", flush=True)
        time.sleep(10)
    fail("Public Pages snapshot did not match the pinned bytes within ten minutes")


def verify_public(source, manifest, commit):
    sentinel = next(row for row in manifest["files"] if row["path"] == "data/layers.json")
    wait_for_public(sentinel["path"], sentinel["sha256"], sentinel["bytes"] + 1)
    archives = [row for row in manifest["files"] if row["path"].endswith(".pmtiles")]
    metadata = [row for row in manifest["files"] if not row["path"].endswith(".pmtiles")]

    def probe(row):
        ranges = [(0, 126), (row["bytes"] // 2, row["bytes"] // 2 + 31),
                  (row["bytes"] - 32, row["bytes"] - 1)]
        results = []
        with (source / row["path"]).open("rb") as stream:
            for start, end in ranges:
                status, headers, body = public_get(row["path"], end - start + 2, (start, end))
                expected_range = f"bytes {start}-{end}/{row['bytes']}"
                assert status == 206 and headers.get("Content-Range") == expected_range, row["path"]
                cors = headers.get("Access-Control-Allow-Origin")
                assert cors in ("*", "https://streetdesignstudio.github.io"), row["path"]
                stream.seek(start)
                assert body == stream.read(end - start + 1), (row["path"], "public byte mismatch")
                results.append({"start": start, "end": end, "status": status,
                    "contentRange": expected_range, "accessControlAllowOrigin": cors,
                    "sha256": hashlib.sha256(body).hexdigest(), "matchesPinnedSource": True})
        return {"path": row["path"], "url": BASE + row["path"], "bytes": row["bytes"],
                "sourceSha256": row["sha256"], "ranges": results}

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        archive_results = list(executor.map(probe, archives))
    metadata_results = []
    for row in metadata:
        status, headers, body = public_get(row["path"], row["bytes"] + 1)
        cors = headers.get("Access-Control-Allow-Origin")
        assert status == 200 and len(body) == row["bytes"] and hashlib.sha256(body).hexdigest() == row["sha256"]
        assert cors in ("*", "https://streetdesignstudio.github.io")
        metadata_results.append({"path": row["path"], "status": status, "bytes": len(body),
            "sha256": row["sha256"], "matchesPinnedSource": True, "accessControlAllowOrigin": cors})
    receipt = {"schema": "sds.map-publication-verification.v1",
        "verifiedAt": dt.datetime.now(dt.timezone.utc).isoformat(), "publicBase": BASE,
        "sourceCommit": SOURCE_COMMIT, "publishedDataCommit": commit,
        "fullFileVerification": {"workflowRun": f"https://github.com/{REPOSITORY}/actions/runs/{os.environ.get('GITHUB_RUN_ID', 'local')}",
            "files": 71, "bytes": 374213565,
            "method": "Full SHA-256 and Git blob hashes verified against the pinned allowlist before publication."},
        "publicHttpVerification": {"archives": 43, "requests": 129,
            "method": "Header, middle and final byte ranges matched pinned source bytes; HTTP 206, exact Content-Range and public CORS required.",
            "fullArchivesDownloadedOverHttp": False}, "archives": archive_results,
        "publicMetadataVerification": {"files": 28,
            "method": "Complete response bytes checked against source SHA-256.", "results": metadata_results}}
    print("Passed 129 public byte-range checks and 28 complete metadata checks.", flush=True)
    return receipt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--checkout", type=Path)
    parser.add_argument("--local-package", type=Path, help="Read-only local verification; disables all publication")
    args = parser.parse_args()
    manifest, manifest_raw = manifest_at(args.manifest)
    args.work.mkdir(parents=True, exist_ok=False)
    source = args.work / "source"
    source.mkdir()
    if args.local_package:
        package = args.local_package
    else:
        assert args.checkout is not None
        check_pages()
        package = args.work / "source-package"
        download_package(package)
    extract_package(package, source, manifest)
    if args.local_package:
        print("Local package extraction and verification completed; no network writes performed.")
        return
    checkout = args.checkout.resolve()
    prepare_checkout(checkout)
    for row in manifest["files"]:
        destination = checkout / row["path"]
        if destination.exists():
            verify_one(destination, row)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / row["path"], destination)
    install_exact(checkout / SNAPSHOT, manifest_raw)
    if not (checkout / ".nojekyll").exists():
        (checkout / ".nojekyll").touch()
    paths = [row["path"] for row in manifest["files"]] + [SNAPSHOT, ".nojekyll"]
    commit = commit_and_push(checkout, paths, "Publish verified 2026-11-30 map snapshot")
    receipt = verify_public(source, manifest, commit)
    receipt_raw = (json.dumps(receipt, indent=2) + "\n").encode()
    (args.work / "publication-verification.json").write_bytes(receipt_raw)
    # Preserve any previous receipt and publish a new immutable run receipt.
    run = os.environ.get("GITHUB_RUN_ID", "local")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    dated_receipt = f"data/verification/20261130-{run}-{attempt}.json"
    install_exact(checkout / dated_receipt, receipt_raw)
    receipt_paths = [dated_receipt]
    if not (checkout / RECEIPT).exists():
        install_exact(checkout / RECEIPT, receipt_raw)
        receipt_paths.append(RECEIPT)
    receipt_commit = commit_and_push(checkout, receipt_paths, "Record verified public map byte ranges")
    wait_for_public(dated_receipt, hashlib.sha256(receipt_raw).hexdigest(), len(receipt_raw) + 1)
    summary = f"Verified 71 files / 374,213,565 bytes; 43 PMTiles; 129 ranges and 28 metadata responses passed.\n\nData commit: `{commit}`\n\nReceipt commit: `{receipt_commit}`\n\n[Public verification receipt]({BASE}{dated_receipt})\n"
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as target:
            target.write(summary)
    print(summary)


if __name__ == "__main__":
    try:
        main()
    except urllib.error.URLError:
        print("Network request failed; request details withheld.", file=sys.stderr)
        sys.exit(1)
