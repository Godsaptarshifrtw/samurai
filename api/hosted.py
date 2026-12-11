"""Stateless Vercel job submission and status API."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
from uuid import uuid4

from flask import Flask, jsonify, redirect, request
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import LIMIT, MAX_SECONDS, format_worker_log, kaggle, kaggle_owner, redact_log

if os.environ.get("VERCEL"):
    os.environ.setdefault("KAGGLE_CONFIG_DIR", "/tmp/fieldtrack-kaggle")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024


class JobError(Exception):
    pass


def signature(text):
    return hmac.new(os.environ["FIELDTRACK_SESSION_SECRET"].encode(), text.encode(), hashlib.sha256).hexdigest()


def session_id():
    value = request.cookies.get("fieldtrack_session", "")
    match = re.fullmatch(r"([a-f0-9]{32})\.(\d+)\.([a-f0-9]{64})", value)
    if match and int(match[2]) >= time.time():
        if hmac.compare_digest(match[3], signature(f"{match[1]}.{match[2]}")):
            return match[1]
    return None


def job_ref(session, token):
    match = re.fullmatch(r"([a-f0-9]{32})\.([a-f0-9]{64})", token)
    if not match or not hmac.compare_digest(match[2], signature(f"job:{session}:{match[1]}")):
        raise JobError("This job link does not belong to your current session.")
    return match[1]


def job_info(session, job_id):
    suffix = hashlib.sha256(f"{session}/{job_id}".encode()).hexdigest()[:20]
    slug = f"fieldtrack-web-{suffix}"
    return slug, f"{kaggle_owner()}/{slug}"


def settings_from(body):
    mode = body.get("mode")
    settings = {"mode": mode, "max_seconds": MAX_SECONDS, "prune": body.get("prune") is True}
    if mode == "text":
        prompt = body.get("prompt", "")
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 120:
            raise JobError("Enter an object description of 1–120 characters.")
        settings["prompt"] = prompt.strip()
    elif mode == "box":
        box = body.get("box")
        if (not isinstance(box, list) or len(box) != 4
                or any(type(value) not in (int, float) for value in box)
                or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)):
            raise JobError("Draw a valid box around the target.")
        settings["box"] = box
    else:
        raise JobError("Choose a targeting method.")
    return settings


def fetch_blob(url, session, job_id, target):
    if not isinstance(url, str):
        raise JobError("Missing uploaded video.")
    parsed = urlsplit(url)
    token = os.environ["BLOB_READ_WRITE_TOKEN"]
    host = re.fullmatch(r"vercel_blob_rw_([A-Za-z0-9]+)_.+", token)
    expected_host = f"{host[1].lower()}.private.blob.vercel-storage.com" if host else None
    if (parsed.scheme != "https" or parsed.netloc != expected_host or parsed.query
            or parsed.fragment or parsed.path != f"/uploads/{session}/{job_id}.mp4"):
        raise JobError("The video must be uploaded to this project's private storage.")
    with requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=(10, 35),
                      stream=True, allow_redirects=False) as response, target.open("wb") as output:
        if response.status_code != 200:
            raise JobError("The private video could not be retrieved.")
        size = 0
        for chunk in response.iter_content(1024 * 1024):
            if size == 0 and chunk[4:8] != b"ftyp":
                raise JobError("Choose a supported MP4 video.")
            size += len(chunk)
            if size > LIMIT:
                raise JobError("Choose an MP4 under 100 MB.")
            output.write(chunk)
        if not size:
            raise JobError("The uploaded video is empty.")


def read_status(kernel):
    from kaggle import api
    from kagglesdk.kernels.types.kernels_api_service import ApiGetKernelSessionStatusRequest

    owner, slug = kernel.split("/", 1)
    item = ApiGetKernelSessionStatusRequest()
    item.user_name = owner
    item.kernel_slug = slug
    with api.build_kaggle_client() as client:
        result = client.kernels.kernels_api_client.get_kernel_session_status(item)
    return str(result.status).split(".")[-1].lower()


def dataset_ready(dataset):
    from kaggle import api

    return api.dataset_status(dataset).strip().lower()


def missing(error):
    # Kaggle also returns 403 for unknown private resources. These slugs are
    # derived server-side under the configured owner, never supplied by a caller.
    return error.response is not None and error.response.status_code in {403, 404}


def submit(session, body):
    job_id = body.get("id", "")
    if not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise JobError("Invalid upload ID.")
    settings = settings_from(body)
    slug, kernel = job_info(session, job_id)
    job_token = f"{job_id}.{signature(f'job:{session}:{job_id}')}"
    try:
        read_status(kernel)
        return jsonify(id=job_token, status="waiting", backend="kaggle"), 202
    except requests.HTTPError as error:
        if not missing(error):
            raise
    dataset = f"{kernel}-input"
    with TemporaryDirectory(prefix="fieldtrack-") as scratch:
        folder = Path(scratch)
        inputs = folder / "input"
        inputs.mkdir()
        try:
            dataset_ready(dataset)
        except requests.HTTPError as error:
            if not missing(error):
                raise
            fetch_blob(body.get("blob"), session, job_id, inputs / "source.mp4")
            (inputs / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
            (inputs / "dataset-metadata.json").write_text(json.dumps({
                "title": f"FieldTrack Web {slug[-20:]} Input", "id": dataset, "licenses": [{"name": "other"}],
                "description": "Private tracking input. Rights remain with the footage owner.",
            }), encoding="utf-8")
            kaggle("datasets", "create", "-p", str(inputs), "--keep-tabular", timeout=120)

        expires = time.monotonic() + 75
        while time.monotonic() < expires:
            try:
                stage = dataset_ready(dataset)
                if stage == "ready":
                    break
                if stage in {"failed", "error"}:
                    raise JobError("Kaggle could not prepare the private input dataset.")
            except requests.HTTPError as error:
                if not missing(error):
                    raise
            time.sleep(3)
        else:
            raise JobError("Kaggle is still preparing the upload. Press Run tracking again to resume submission.")

        script = folder / "kernel"
        script.mkdir()
        (script / "track.py").write_bytes((ROOT / "kaggle_worker.py").read_bytes())
        (script / "kernel-metadata.json").write_text(json.dumps({
            "id": kernel, "title": f"FieldTrack Web {slug[-20:]}", "code_file": "track.py",
            "language": "python", "kernel_type": "script", "is_private": True,
            "enable_gpu": True, "enable_internet": True, "dataset_sources": [dataset],
        }), encoding="utf-8")
        kaggle("kernels", "push", "-p", str(script), "--accelerator", "NvidiaTeslaT4", "--timeout", "3600",
               timeout=45)
    return jsonify(id=job_token, status="waiting", backend="kaggle"), 202


def output_files(kernel):
    from kaggle import api
    from kagglesdk.kernels.types.kernels_api_service import ApiListKernelSessionOutputRequest

    owner, slug = kernel.split("/", 1)
    listing = ApiListKernelSessionOutputRequest()
    listing.user_name = owner
    listing.kernel_slug = slug
    with api.build_kaggle_client() as client:
        response = client.kernels.kernels_api_client.list_kernel_session_output(listing)
    return {item.file_name: item.url for item in response.files or []}, response.log or ""


def result_status(kernel, token):
    state = read_status(kernel)
    status = {"running": "running", "queued": "waiting", "pending": "waiting"}.get(state, "waiting")
    job = {"id": token, "status": status, "backend": "kaggle"}
    if state in {"error", "failed", "cancelled", "canceled", "timeout", "timed_out"}:
        return {**job, "status": "failed", "error": f"Kaggle reported {state}. Check Job logs."}
    if state in {"complete", "completed"}:
        files, _ = output_files(kernel)
        report = {}
        if files.get("report.json"):
            response = requests.get(files["report.json"], timeout=15)
            response.raise_for_status()
            report = response.json()
        if report.get("error") or not files.get("tracked.mp4"):
            return {**job, "status": "failed", "error": report.get("error", "Kaggle returned no video.")}
        return {**job, "status": "complete", "report": report,
                "result_url": f"/api/hosted?action=video&job={token}"}
    return job


@app.after_request
def prevent_cache(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/api/hosted", methods=["GET", "POST"])
def hosted():
    action = request.args.get("action", "")
    missing_settings = []
    if not os.environ.get("BLOB_READ_WRITE_TOKEN"):
        missing_settings.append("private video storage")
    if not kaggle_owner():
        missing_settings.append("Kaggle credentials")
    if not all(os.environ.get(key) for key in ("FIELDTRACK_ACCESS_CODE", "FIELDTRACK_SESSION_SECRET")):
        missing_settings.append("visitor access")
    ready = not missing_settings
    session = session_id() if ready else None
    if action == "config" and request.method == "GET":
        return jsonify(configured=bool(session), hosted=True, available=ready, session=session,
                       missing=missing_settings)
    if not ready:
        return jsonify(error="The hosted FieldTrack environment is not configured."), 503
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify(error="Invalid request body."), 400
    if action == "login" and request.method == "POST":
        code = body.get("code")
        if not isinstance(code, str) or not hmac.compare_digest(code.encode(), os.environ["FIELDTRACK_ACCESS_CODE"].encode()):
            return jsonify(error="Incorrect FieldTrack access code."), 403
        if not session:
            session = uuid4().hex
        value = f"{session}.{int(time.time()) + 604800}"
        response = jsonify(configured=True, session=session)
        response.set_cookie("fieldtrack_session", f"{value}.{signature(value)}", max_age=604800,
                            secure=True, httponly=True, samesite="Strict")
        return response
    if not session:
        return jsonify(error="Enter the FieldTrack access code first."), 401
    try:
        if action == "submit" and request.method == "POST":
            return submit(session, body)
        if request.method != "GET":
            return jsonify(error="Unknown action."), 404
        token = request.args.get("job", "")
        _, kernel = job_info(session, job_ref(session, token))
        if action == "status":
            return jsonify(result_status(kernel, token))
        if action in {"logs", "video"}:
            files, log = output_files(kernel)
            if action == "logs":
                return jsonify(local="Video submitted. Job status is read directly from Kaggle.",
                               kaggle=format_worker_log(log[-200_000:]))
            if files.get("tracked.mp4"):
                return redirect(files["tracked.mp4"], 302)
        return jsonify(error="This output is not ready."), 404
    except JobError as error:
        return jsonify(error=str(error)), 400
    except (RuntimeError, requests.RequestException, subprocess.TimeoutExpired, ValueError) as error:
        app.logger.warning("Hosted Kaggle request failed: %s", redact_log(str(error))[:500])
        return jsonify(error="Kaggle did not respond. Try again shortly; keep the same upload open."), 502
