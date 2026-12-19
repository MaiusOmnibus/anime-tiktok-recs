"""Google Drive integration.

The pipeline writes everything into a local staging tree that mirrors the
Drive layout exactly:

    output/Anime TikTok Content/
        Finished Images/<YYYY-MM-DD - topic>/<Title>_<N>_Episodes_<Genre>.png
        Original Screenshots/<YYYY-MM-DD - topic>/<Title>/...  + sources.json
        Reference Templates/layout_template.png
        Anime Information/<YYYY-MM-DD - topic>/<Title>.json, caption.txt, project.json
        Ready to Post/<YYYY-MM-DD - topic>/  images + caption.txt
        Already Posted/

That tree is then synced to Drive by one of three backends:

* ``api``      Google Drive API (OAuth "Desktop app" client or service account).
               Put ``client_secret.json`` (or ``service_account.json``) in
               ``credentials/`` and run ``python -m anime_tiktok drive-auth``.
* ``local``    A Google Drive for desktop synced folder: set
               ANIME_TIKTOK_DRIVE_SYNC_DIR=/path/to/My Drive and files are copied there.
* ``manifest`` Writes ``upload_manifest.json`` so an assistant with an
               authorised Google Drive connector can perform the upload
               (this is what Claude uses in a cloud session).

Every upload is verified (Drive's md5Checksum must equal the local file's).
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import shutil
from pathlib import Path

from . import config

STAGING_ROOT = config.OUTPUT_DIR / config.DRIVE_ROOT_NAME
SCOPES = ["https://www.googleapis.com/auth/drive.file"]
TOKEN = config.CREDENTIALS_DIR / "token.json"
CLIENT_SECRET = config.CREDENTIALS_DIR / "client_secret.json"
SERVICE_ACCOUNT = config.CREDENTIALS_DIR / "service_account.json"
UPLOAD_LOG = config.DATA_DIR / "drive_uploads.json"


def ensure_staging() -> Path:
    for sub in config.DRIVE_SUBFOLDERS:
        (STAGING_ROOT / sub).mkdir(parents=True, exist_ok=True)
    return STAGING_ROOT


def md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def project_files(project: str, include_all_candidates: bool = False) -> list[Path]:
    files = []
    for sub in config.DRIVE_SUBFOLDERS:
        d = STAGING_ROOT / sub / project
        if d.exists():
            for p in sorted(d.rglob("*")):
                if p.is_file():
                    if sub == "Original Screenshots" and "candidates" in p.parts and not include_all_candidates:
                        continue
                    files.append(p)
    tmpl = STAGING_ROOT / "Reference Templates"
    files += sorted(p for p in tmpl.glob("*") if p.is_file())
    return files


def _load_log() -> dict:
    return json.loads(UPLOAD_LOG.read_text()) if UPLOAD_LOG.exists() else {}


def _save_log(log: dict) -> None:
    UPLOAD_LOG.write_text(json.dumps(log, indent=2))


# --------------------------------------------------------------------------- manifest

def write_manifest(project: str, include_all_candidates: bool = False) -> Path:
    entries = []
    for p in project_files(project, include_all_candidates):
        rel = p.relative_to(STAGING_ROOT)
        entries.append({
            "local_path": str(p), "drive_folders": [config.DRIVE_ROOT_NAME, *rel.parts[:-1]],
            "name": p.name, "mime": mimetypes.guess_type(p.name)[0] or "application/octet-stream",
            "md5": md5(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
        })
    out = STAGING_ROOT / "Anime Information" / project / "upload_manifest.json"
    out.write_text(json.dumps({"project": project, "root": config.DRIVE_ROOT_NAME,
                               "subfolders": config.DRIVE_SUBFOLDERS, "files": entries}, indent=2))
    return out


# --------------------------------------------------------------------------- local sync folder

def sync_local(project: str, include_all_candidates: bool = True) -> Path:
    base = os.environ.get("ANIME_TIKTOK_DRIVE_SYNC_DIR")
    if not base:
        raise RuntimeError("Set ANIME_TIKTOK_DRIVE_SYNC_DIR to your Google Drive for desktop folder.")
    dest_root = Path(base) / config.DRIVE_ROOT_NAME
    for sub in config.DRIVE_SUBFOLDERS:
        (dest_root / sub).mkdir(parents=True, exist_ok=True)
    for p in project_files(project, include_all_candidates):
        d = dest_root / p.relative_to(STAGING_ROOT)
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, d)
        if md5(d) != md5(p):
            raise RuntimeError(f"Copy verification failed: {d}")
    return dest_root / "Finished Images" / project


# --------------------------------------------------------------------------- Drive API

def _credentials():
    from google.oauth2.credentials import Credentials
    if SERVICE_ACCOUNT.exists():
        from google.oauth2 import service_account
        return service_account.Credentials.from_service_account_file(str(SERVICE_ACCOUNT), scopes=SCOPES)
    if TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
        if creds.expired and creds.refresh_token:
            from google.auth.transport.requests import Request
            creds.refresh(Request())
            TOKEN.write_text(creds.to_json())
        return creds
    raise RuntimeError("Google Drive not authorised yet - run: python -m anime_tiktok drive-auth")


def authorize(redirected_url: str | None = None) -> str:
    """Two-step OAuth for headless machines: first call prints the consent URL;
    after approving, paste the full redirected http://localhost/... URL back."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    if not CLIENT_SECRET.exists():
        raise RuntimeError(f"Missing {CLIENT_SECRET}. Create an OAuth client (Desktop app) in "
                           "Google Cloud Console with the Drive API enabled and save its JSON there.")
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES,
                                                     redirect_uri="http://localhost:8765/")
    state_file = config.CREDENTIALS_DIR / ".oauth_state.json"
    if redirected_url is None:
        url, state = flow.authorization_url(access_type="offline", prompt="consent")
        state_file.write_text(json.dumps({"state": state, "verifier": flow.code_verifier}))
        return url
    st = json.loads(state_file.read_text())
    flow.code_verifier = st["verifier"]
    os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")  # localhost redirect only
    flow.fetch_token(authorization_response=redirected_url)
    TOKEN.write_text(flow.credentials.to_json())
    state_file.unlink(missing_ok=True)
    return "authorised"


class DriveAPI:
    def __init__(self):
        from googleapiclient.discovery import build
        self.svc = build("drive", "v3", credentials=_credentials(), cache_discovery=False)
        self._folders: dict[tuple, str] = {}

    def folder(self, parts: list[str]) -> str:
        parent = "root"
        for i, name in enumerate(parts):
            key = tuple(parts[: i + 1])
            if key in self._folders:
                parent = self._folders[key]
                continue
            q = (f"name = '{name.replace(chr(39), chr(92) + chr(39))}' and '{parent}' in parents and "
                 "mimeType = 'application/vnd.google-apps.folder' and trashed = false")
            found = self.svc.files().list(q=q, fields="files(id)", pageSize=1).execute()["files"]
            if found:
                parent = found[0]["id"]
            else:
                parent = self.svc.files().create(body={
                    "name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent]},
                    fields="id").execute()["id"]
            self._folders[key] = parent
        return parent

    def upload(self, path: Path, parts: list[str]) -> dict:
        from googleapiclient.http import MediaFileUpload
        parent = self.folder(parts)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        q = f"name = '{path.name.replace(chr(39), chr(92) + chr(39))}' and '{parent}' in parents and trashed = false"
        existing = self.svc.files().list(q=q, fields="files(id,md5Checksum)").execute()["files"]
        local_md5 = md5(path)
        if existing and existing[0].get("md5Checksum") == local_md5:
            return {"id": existing[0]["id"], "md5Checksum": local_md5, "skipped": True}
        media = MediaFileUpload(str(path), mimetype=mime, resumable=True)
        if existing:
            f = self.svc.files().update(fileId=existing[0]["id"], media_body=media,
                                        fields="id,md5Checksum,webViewLink").execute()
        else:
            f = self.svc.files().create(body={"name": path.name, "parents": [parent]}, media_body=media,
                                        fields="id,md5Checksum,webViewLink").execute()
        check = self.svc.files().get(fileId=f["id"], fields="md5Checksum,size").execute()
        if check.get("md5Checksum") != local_md5:
            raise RuntimeError(f"Upload verification failed for {path}")
        return f

    def move_folder(self, project: str, src: str, dst: str) -> None:
        src_id = self.folder([config.DRIVE_ROOT_NAME, src, project])
        dst_parent = self.folder([config.DRIVE_ROOT_NAME, dst])
        meta = self.svc.files().get(fileId=src_id, fields="parents").execute()
        self.svc.files().update(fileId=src_id, addParents=dst_parent,
                                removeParents=",".join(meta["parents"]), fields="id").execute()


def upload_api(project: str, include_all_candidates: bool = True) -> str:
    api = DriveAPI()
    root = api.folder([config.DRIVE_ROOT_NAME])
    for sub in config.DRIVE_SUBFOLDERS:
        api.folder([config.DRIVE_ROOT_NAME, sub])
    log = _load_log()
    for p in project_files(project, include_all_candidates):
        rel = p.relative_to(STAGING_ROOT)
        res = api.upload(p, [config.DRIVE_ROOT_NAME, *rel.parts[:-1]])
        log[str(rel)] = {"id": res["id"], "md5": res["md5Checksum"]}
    _save_log(log)
    fid = api.folder([config.DRIVE_ROOT_NAME, "Finished Images", project])
    return f"https://drive.google.com/drive/folders/{fid}  (root: https://drive.google.com/drive/folders/{root})"


def mark_posted(project: str, backend: str) -> None:
    src = STAGING_ROOT / "Ready to Post" / project
    dst = STAGING_ROOT / "Already Posted" / project
    if src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
    if backend == "api":
        DriveAPI().move_folder(project, "Ready to Post", "Already Posted")
    elif backend == "local" and os.environ.get("ANIME_TIKTOK_DRIVE_SYNC_DIR"):
        root = Path(os.environ["ANIME_TIKTOK_DRIVE_SYNC_DIR"]) / config.DRIVE_ROOT_NAME
        if (root / "Ready to Post" / project).exists():
            shutil.move(str(root / "Ready to Post" / project), str(root / "Already Posted" / project))
