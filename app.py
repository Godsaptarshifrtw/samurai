import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path
import re
import shutil
import subprocess
import sys
from threading import Lock
import time
from uuid import uuid4

from flask import Flask, abort, jsonify, request, send_file


ROOT = Path(__file__).resolve().parent
JOBS = Path(os.environ.get("TRACKING_DATA_DIR", ROOT / ".jobs")).resolve()
LIMIT = 100 * 1024 * 1024
MAX_SECONDS = 45
OWNER = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
FINISHED = {"complete", "failed"}
LOG_LIMIT = 256 * 1024
KAGGLE_CLI = [sys.executable, "-u", "-c", "from kaggle.cli import main; raise SystemExit(main())"]
STAGE_LOGS = {
    "queued": "Video received. Added to the local queue.",
    "uploading": "Uploading video and target to a private Kaggle dataset.",
    "submitting": "Input dataset is ready. Submitting SAMURAI to Kaggle.",
    "waiting": "Waiting for a Kaggle GPU.",
    "running": "Kaggle started the job. Setup and tracking are running.",
    "running_local": "Tracking on the local GPU.",
    "reconnecting": "Retrying the connection to Kaggle.",
    "downloading": "Kaggle finished. Downloading the video and tracking report.",
    "complete": "Verified that the result video is available.",
    "failed": "Tracking stopped.",
}
app = Flask(__name__, static_folder="static", static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = LIMIT + 128 * 1024
executor = ThreadPoolExecutor(max_workers=1)
local_executor = ThreadPoolExecutor(max_workers=1)
local_worker = None
metadata_lock = Lock()


def write_json(path, payload):
    with metadata_lock:
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps(payload), encoding="utf-8")
        pending.replace(path)


def redact_log(output):
    for variable in ("KAGGLE_API_TOKEN", "KAGGLE_KEY"):
        secret = os.environ.get(variable)
        if secret:
            output = output.replace(secret, "[redacted]")
    return re.sub(
        r"(?i)([?&](?:x-amz-[\w-]+|x-goog-[\w-]+|token|signature|key)=)[^&\s]+",
        r"\1[redacted]", output,
    )


def append_event(folder, message):
    timestamp = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    with metadata_lock, (folder / "events.log").open("a", encoding="utf-8") as stream:
        stream.write(f"[{timestamp}] {redact_log(message)}\n")


def record_stage(folder, job, status, **fields):
    previous = job.get("status")
    job.update(status=status, **fields)
    write_json(folder / "job.json", job)
    if previous != status or not (folder / "events.log").exists():
        suffix = f" {redact_log(fields['error'])}" if fields.get("error") else ""
        append_event(folder, f"{STAGE_LOGS[status]}{suffix}")


def capture_worker_log(folder, kernel):
    try:
        log = redact_log(kaggle("kernels", "logs", kernel, timeout=12))
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return
    if log:
        path = folder / "kaggle.log"
        with metadata_lock:
            path.write_text(log.rstrip() + "\n", encoding="utf-8")


def follow_worker_log(folder, kernel):
    with (folder / "kaggle-live.log").open("wb") as stream:
        return subprocess.Popen(
            KAGGLE_CLI + ["kernels", "logs", kernel, "--follow"],
            stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )


def format_worker_log(log):
    if log.lstrip().startswith("[{"):
        try:
            events = json.loads(log)
            log = "".join(
                f"[{event['time']:.1f}s {event['stream_name']}] {event['data']}"
                for event in events
            )
        except (ValueError, TypeError, KeyError):
            pass
    return redact_log(re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", log))


def run_timings(events, worker_log):
    milestones = {}
    previous = -1
    day_offset = 0
    for line in events.splitlines():
        match = re.match(r"^\[(\d\d):(\d\d):(\d\d) UTC\] (.*)$", line)
        if not match:
            continue
        hours, minutes, seconds = map(int, match.groups()[:3])
        clock = hours * 3600 + minutes * 60 + seconds
        if clock < previous - 12 * 3600:
            day_offset += 24 * 3600
        previous = clock
        for stage, label in STAGE_LOGS.items():
            if match[4].startswith(label):
                milestones.setdefault(stage, day_offset + clock)
                break

    stages = {
        "local_queue_seconds": ("queued", "uploading"),
        "upload_submit_seconds": ("uploading", "waiting"),
        "gpu_queue_seconds": ("waiting", "running"),
        "gpu_job_seconds": ("running", "downloading"),
        "download_seconds": ("downloading", "complete"),
        "total_seconds": ("queued" if "queued" in milestones else "uploading", "complete"),
    }
    if "running_local" in milestones:
        stages["local_queue_seconds"] = ("queued", "running_local")
    timings = {
        label: milestones[end] - milestones[start]
        for label, (start, end) in stages.items()
        if start in milestones and end in milestones and milestones[end] >= milestones[start]
    }

    # Kaggle's archived log includes worker timestamps even for earlier runs.
    try:
        records = json.loads(worker_log)
        worker_stages = {}
        for stage, label in {
            "start": "GPU ready:",
            "track": "Tracking ",
            "encode": "Encoding the annotated MP4",
            "finish": "Annotated video is ready.",
        }.items():
            worker_stages[stage] = next(
                record["time"] for record in records
                if isinstance(record.get("time"), (int, float)) and record.get("data", "").startswith(label)
            )
        for name, start, end in (
            ("worker_setup_seconds", "start", "track"),
            ("worker_seconds", "start", "finish"),
            ("encoding_seconds", "encode", "finish"),
        ):
            timings[name] = round(worker_stages[end] - worker_stages[start], 3)
    except (AttributeError, KeyError, StopIteration, TypeError, ValueError):
        pass
    return timings


def kaggle(*args, timeout=180):
    result = subprocess.run(KAGGLE_CLI + list(args), capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode:
        output = redact_log((result.stderr or result.stdout).strip())
        raise RuntimeError(output[-700:] or "Kaggle command failed.")
    return result.stdout.strip()


def transient_kaggle_error(error):
    if isinstance(error, subprocess.TimeoutExpired):
        return True
    return bool(re.search(
        r"ConnectionError|HTTPSConnectionPool|unreachable network|temporarily unavailable|"
        r"\b(?:429|500|502|503|504)\s+(?:Client|Server|Error)",
        str(error), re.IGNORECASE,
    ))


def wait_for(command, ready, failed, timeout, on_status=None):
    deadline = time.monotonic() + timeout
    delay = 8
    while time.monotonic() < deadline:
        try:
            output = kaggle(*command, timeout=45).lower()
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            if not transient_kaggle_error(error):
                raise
            if on_status:
                on_status("reconnecting")
            time.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        delay = 8
        # Notebook failures can include a second line with the failure message.
        match = re.search(r'has status "([^"]+)"', output)
        value = match[1] if match else output.splitlines()[-1] if output else ""
        status = value.strip().split(".")[-1]
        if status in ready:
            return
        if status in failed:
            raise RuntimeError(f"Kaggle reported {status}. Open the Kaggle run to inspect its logs.")
        if on_status:
            on_status(status)
        time.sleep(8)
    raise RuntimeError("Timed out waiting for Kaggle. Check the run on Kaggle before submitting again.")


def finish_job(folder, job, kernel):
    follower = None
    started_log = False

    def stage(status, **fields):
        record_stage(folder, job, status, **fields)

    def update_status(status):
        nonlocal follower, started_log
        next_status = {
            "running": "running", "queued": "waiting", "pending": "waiting",
            "reconnecting": "reconnecting",
        }.get(status)
        if next_status and next_status != job["status"]:
            stage(next_status)
        if status == "running" and not started_log:
            started_log = True
            try:
                follower = follow_worker_log(folder, kernel)
            except OSError:
                capture_worker_log(folder, kernel)

    stage("waiting", error=None)
    try:
        wait_for(("kernels", "status", kernel), {"complete", "completed"},
                 {"error", "failed", "cancelled", "canceled", "timeout", "timed_out"}, 5400,
                 update_status)
        capture_worker_log(folder, kernel)
        for attempt in range(4):
            stage("downloading")
            try:
                kaggle("kernels", "output", kernel, "-p", str(folder),
                       "--file-pattern", r"(^|/)(tracked\.mp4|report\.json)$", "--force", timeout=180)
                break
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                if attempt == 3 or not transient_kaggle_error(error):
                    raise
                stage("reconnecting")
                time.sleep(8 * (attempt + 1))
        report_file = folder / "report.json"
        report = json.loads(report_file.read_text(encoding="utf-8")) if report_file.is_file() else {}
        if report.get("error"):
            raise RuntimeError(report["error"])
        result = folder / "tracked.mp4"
        if not result.is_file() or not result.stat().st_size:
            raise RuntimeError("Kaggle finished without producing a playable result.")
        stage("complete", report=report, result_url=f"/api/jobs/{job['id']}/video")
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        capture_worker_log(folder, kernel)
        stage("failed", error=str(exc))
    finally:
        if follower is not None and follower.poll() is None:
            follower.terminate()
            try:
                follower.wait(timeout=5)
            except subprocess.TimeoutExpired:
                follower.kill()


def run_job(folder, job, owner):
    def stage(status, **fields):
        record_stage(folder, job, status, **fields)

    slug = f"fieldtrack-{job['id'][:16]}"
    dataset = f"{owner}/{slug}-input"
    kernel = f"{owner}/{slug}"
    try:
        stage("uploading", kaggle_url=f"https://www.kaggle.com/code/{kernel}")
        inputs = folder / "input"
        write_json(inputs / "dataset-metadata.json", {
            "title": f"FieldTrack {job['id'][:16]} Input", "id": dataset,
            "licenses": [{"name": "other"}],
            "description": "Private tracking input. Rights remain with the footage owner.",
        })
        kaggle("datasets", "create", "-p", str(inputs), "--keep-tabular", timeout=600)
        wait_for(("datasets", "status", dataset), {"ready"}, {"error", "failed"}, 600)
        stage("submitting")
        script = folder / "kernel"
        script.mkdir()
        shutil.copyfile(ROOT / "kaggle_worker.py", script / "track.py")
        write_json(script / "kernel-metadata.json", {
            "id": kernel, "title": f"FieldTrack {job['id'][:16]}",
            "code_file": "track.py", "language": "python", "kernel_type": "script",
            "is_private": True, "enable_gpu": True, "enable_internet": True,
            "dataset_sources": [dataset],
        })
        kaggle("kernels", "push", "-p", str(script), "--accelerator", "NvidiaTeslaT4",
               "--timeout", "3600")
        finish_job(folder, job, kernel)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        stage("failed", error=str(exc))


def run_local_job(folder, job):
    record_stage(folder, job, "running_local", error=None)
    try:
        settings = json.loads((folder / "input/settings.json").read_text(encoding="utf-8"))
        report = local_worker.track(folder, settings, lambda message: append_event(folder, message))
        record_stage(folder, job, "complete", report=report,
                     result_url=f"/api/jobs/{job['id']}/video")
    except Exception as error:
        record_stage(folder, job, "failed", error=redact_log(str(error)))


@app.before_request
def local_requests_only():
    if request.host not in {"localhost:5070", "127.0.0.1:5070", "localhost", "127.0.0.1"}:
        abort(400)
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if origin and origin != request.host_url.rstrip("/"):
            abort(403)


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/config")
def config():
    return jsonify(configured=bool(kaggle_owner()),
                   max_mb=100, max_seconds=MAX_SECONDS,
                   local={"warming": local_worker.predictor is None, "error": local_worker.error}
                   if local_worker else None)


def kaggle_owner():
    owner = os.environ.get("KAGGLE_USERNAME", "")
    if OWNER.fullmatch(owner) and (os.environ.get("KAGGLE_API_TOKEN") or os.environ.get("KAGGLE_KEY")):
        return owner
    return None


@app.errorhandler(413)
def too_large(_error):
    return jsonify(error="Choose an MP4 under 100 MB."), 413


@app.post("/api/jobs")
def submit():
    backend = request.form.get("backend") or ("local" if local_worker else "kaggle")
    owner = kaggle_owner()
    if backend not in {"local", "kaggle"}:
        return jsonify(error="Select either Local GPU or Kaggle GPU."), 400
    if backend == "local" and not local_worker:
        return jsonify(error="Local GPU is unavailable on this server."), 503
    if backend == "kaggle" and not owner:
        return jsonify(error="Start the server with --connect or --credentials-file to configure Kaggle."), 503
    video = request.files.get("video")
    if not video or not video.filename.lower().endswith(".mp4"):
        return jsonify(error="Choose an MP4 video."), 400
    # An ISO-BMFF file typically starts with its file type box. FFmpeg performs full validation.
    header = video.stream.read(16)
    video.stream.seek(0)
    if header[4:8] != b"ftyp":
        return jsonify(error="The uploaded file is not a supported MP4."), 400

    mode = request.form.get("mode")
    prompt = request.form.get("prompt", "").strip()
    options = {"mode": mode, "max_seconds": MAX_SECONDS,
               "prune": request.form.get("prune") == "true"}
    if mode == "text":
        if not prompt or len(prompt) > 120:
            return jsonify(error="Enter an object description of 1–120 characters."), 400
        options["prompt"] = prompt
    elif mode == "box":
        try:
            box = json.loads(request.form.get("box", "null"))
            x1, y1, x2, y2 = box
            if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                raise ValueError
        except (TypeError, ValueError):
            return jsonify(error="Draw a box around the object in the first frame."), 400
        options["box"] = box
    else:
        return jsonify(error="Select a targeting method."), 400

    job = {"id": uuid4().hex, "status": "queued", "filename": Path(video.filename).name, "backend": backend}
    folder = JOBS / job["id"]
    inputs = folder / "input"
    inputs.mkdir(parents=True)
    source = inputs / "source.mp4"
    video.save(source)
    if source.stat().st_size > LIMIT:
        source.unlink()
        return jsonify(error="Choose an MP4 under 100 MB."), 413
    write_json(inputs / "settings.json", options)
    record_stage(folder, job, "queued")
    if backend == "local":
        local_executor.submit(run_local_job, folder, job.copy())
    else:
        executor.submit(run_job, folder, job.copy(), owner)
    return jsonify(job), 202


def get_job(job_id):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        abort(404)
    folder = JOBS / job_id
    if not (folder / "job.json").is_file():
        abort(404)
    with metadata_lock:
        return folder, json.loads((folder / "job.json").read_text(encoding="utf-8"))


@app.get("/api/jobs/<job_id>")
def status(job_id):
    return jsonify(get_job(job_id)[1])


@app.get("/api/jobs/<job_id>/logs")
def job_logs(job_id):
    folder, job = get_job(job_id)

    def read_log(name):
        with metadata_lock:
            try:
                with (folder / name).open("rb") as stream:
                    size = stream.seek(0, os.SEEK_END)
                    stream.seek(max(0, size - LOG_LIMIT))
                    contents = stream.read().decode("utf-8", errors="replace")
                if size > LOG_LIMIT:
                    _, _, contents = contents.partition("\n")
                    return "[Earlier log lines omitted]\n" + contents
                return contents
            except FileNotFoundError:
                return ""

    worker_log = (
        read_log(f"fieldtrack-{job_id[:16]}.log")
        or read_log("kaggle.log")
        or read_log("kaggle-live.log")
    )
    events = read_log("events.log")
    return jsonify(local=events or STAGE_LOGS.get(job["status"], ""),
                   kaggle=format_worker_log(worker_log), timings=run_timings(events, worker_log))


@app.get("/api/jobs/<job_id>/video")
def result_video(job_id):
    folder, job = get_job(job_id)
    if job["status"] != "complete":
        abort(404)
    return send_file(folder / "tracked.mp4", mimetype="video/mp4", conditional=True,
                     as_attachment=request.args.get("download") == "1",
                     download_name="fieldtrack-result.mp4")


def load_legacy_credentials(path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        username = payload["username"]
        key = payload["key"]
        if not isinstance(username, str) or not OWNER.fullmatch(username.strip().lower()):
            raise ValueError
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", key.strip()):
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError):
        raise ValueError("Expected a readable Kaggle JSON file with a username and legacy API key.") from None
    os.environ.pop("KAGGLE_API_TOKEN", None)
    os.environ["KAGGLE_USERNAME"] = username.strip().lower()
    os.environ["KAGGLE_KEY"] = key.strip()


def main():
    global local_worker
    parser = argparse.ArgumentParser()
    authentication = parser.add_mutually_exclusive_group()
    authentication.add_argument("--connect", action="store_true", help="Prompt for Kaggle credentials.")
    authentication.add_argument("--credentials-file", type=Path, help="Read an existing legacy Kaggle JSON file.")
    parser.add_argument("--local-model-dir", type=Path, help="Enable the persistent local GPU worker.")
    args = parser.parse_args()
    if args.credentials_file:
        try:
            load_legacy_credentials(args.credentials_file)
        except ValueError as exc:
            parser.error(str(exc))
    if args.connect:
        if not os.environ.get("KAGGLE_USERNAME"):
            os.environ["KAGGLE_USERNAME"] = input("Kaggle username: ").strip().lower()
        if not (os.environ.get("KAGGLE_API_TOKEN") or os.environ.get("KAGGLE_KEY")):
            os.environ["KAGGLE_API_TOKEN"] = getpass("Kaggle API token (hidden): ").strip()
        if not kaggle_owner():
            parser.error("Supply your Kaggle username and API token.")
    if args.local_model_dir:
        from local_worker import LocalWorker

        local_worker = LocalWorker(args.local_model_dir)
        local_executor.submit(local_worker.warm_in_background)
    # Resume existing Kaggle runs without uploading the video or using another GPU run.
    for metadata in JOBS.glob("*/job.json"):
        job = json.loads(metadata.read_text(encoding="utf-8"))
        if job.get("backend") == "local":
            if local_worker and job["status"] not in FINISHED:
                local_executor.submit(run_local_job, metadata.parent, job)
            continue
        owner = kaggle_owner()
        expected_kernel = f"{owner}/fieldtrack-{job['id'][:16]}"
        saved_run = job.get("kaggle_url") == f"https://www.kaggle.com/code/{expected_kernel}"
        resume = job["status"] in {"waiting", "running", "downloading", "reconnecting"} or (
            job["status"] == "failed" and transient_kaggle_error(job.get("error"))
        )
        if owner and saved_run and resume:
            record_stage(metadata.parent, job, "reconnecting", error=None)
            executor.submit(finish_job, metadata.parent, job, expected_kernel)
        elif owner and job["status"] == "queued":
            executor.submit(run_job, metadata.parent, job, owner)
        elif job["status"] not in FINISHED:
            record_stage(metadata.parent, job, "failed",
                         error="The local server restarted. Check the Kaggle run before submitting again.")
    app.run(host="127.0.0.1", port=5070, threaded=True)


if __name__ == "__main__":
    main()
