# FieldTrack

FieldTrack tracks one object in a prerecorded MP4 on a local NVIDIA GPU or in a private Kaggle GPU job. It supports a text description and a box drawn on the first frame. The output is a browser-playable MP4 with the object mask and bounding box.

## Fast local GPU mode on Windows

Run the setup script from PowerShell in the extracted folder. It downloads CUDA PyTorch, SAMURAI, and the SAM 2.1 Tiny checkpoint. An NVIDIA GPU with a compatible driver, Python, and Git are required.

```powershell
& '.\Setup Local GPU.ps1'
```

Launch **Start FieldTrack.cmd** and keep its window running. Choose **Local GPU**. SAMURAI stays loaded for subsequent uploads. The first text-prompt run downloads and caches OWLv2. Box selection skips the detector. To make both processing options available, launch with both `--local-model-dir .local-models` and either `--connect` or `--credentials-file`.

## Run on Windows

With Python 3.11 or later installed, double-click `Start FieldTrack.cmd` in the extracted folder. You can also open PowerShell in this folder and run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade -r requirements.txt
.\.venv\Scripts\python.exe app.py --connect
```

Enter the username from your Kaggle profile URL and a token from [Kaggle API settings](https://www.kaggle.com/settings/api). The token prompt is hidden. The server keeps it in its process environment. You can also set the `KAGGLE_USERNAME` and `KAGGLE_API_TOKEN` environment variables before launch. The GPU run needs a Kaggle account with GPU quota and permission to enable notebook internet.

If you downloaded the legacy `kaggle.json` file, start the server with its location. The server reads the existing file and does not copy it into the project.

```powershell
.\.venv\Scripts\python.exe app.py --credentials-file "$env:USERPROFILE\Downloads\kaggle.json"
```

Open [FieldTrack](http://127.0.0.1:5070) and select an MP4 up to 100 MB. FieldTrack processes the first 45 seconds in a 24 FPS, muted MP4. Pick **Describe it** and enter an object visible at the start of the clip, or pick **Draw a box** and drag tightly around that object. Choose **Run tracking** and leave the local server running. The tab can be reloaded while the server waits for the job.

## How tracking works

**Tracking output** shows a loader and the current stage while a job is active. Expand **Job logs** for local upload, queue, and download events and the Kaggle worker transcript. Worker logs appear when Kaggle exposes them and remain available with the completed output.

**Run metrics** appears below the logs when the result is ready. It distinguishes processing FPS from playback FPS and reports GPU wait, worker time, download, and total turnaround when timestamps are available. New GPU runs also report output resolution and peak memory allocated by PyTorch. The panel shows only values available for that job.

The text path runs OWLv2 on the first frame and uses its highest-scoring detection as the SAMURAI prompt. The box path gives SAMURAI your coordinates directly and skips OWLv2. Both paths use SAM 2.1 Hiera Tiny at 640×640 model input. The optional experimental memory filter skips redundant non-conditioning spatial memories during attention using pooled-feature cosine similarity. This reduces the number of spatial memories attended, while the predictor still stores its history. Result FPS includes tracking, mask rendering, and writing intermediate frames. It excludes Kaggle queue time, environment setup, and final transcoding.

Each submission creates a private Kaggle dataset and a private Kaggle script using your account. You can open the run from the output panel to inspect logs. The app retains the Kaggle job and its input dataset in your account for inspection. Local input and output files are stored under `.jobs`. Only upload footage you are allowed to transfer to Kaggle. After a restart with the same Kaggle account, FieldTrack resumes monitoring submitted jobs. The server listens only on this computer.

## Hosting the interface on Vercel

Deploy the browser interface to Vercel and run the tracking API on a separate, long-running host. The API manages the job queue and asks Kaggle T4 ×2 to run SAMURAI. It does not need its own GPU when using Kaggle. The current `app.py` is a local server and needs the changes below before it is exposed on the internet.

1. Put the FieldTrack source in a Git repository. Keep `kaggle.json`, credentials, uploaded clips, results, and local model downloads out of the repository.
2. Import the repository into Vercel. Select **Other** as the framework preset and **static** as the root directory (or the path to its folder if the repository is a monorepo). The folder contains `index.html`, JavaScript, and CSS and needs no build step. This publishes the interface.
3. Deploy the API separately on a host with a long-running Python process and persistent storage. Use a production WSGI server with one worker process until the in-process queue is replaced by a shared durable queue. Move Flask's command-line-only job recovery into the hosted startup path, configure `TRACKING_DATA_DIR` on a persistent volume, and keep job processing active while the process is running. Restrict incoming requests to HTTPS.
4. Add sign-in and per-user job ownership before exposing the API. Use the same project account to control who can upload, read job logs, and download results. Configure an explicit CORS allowlist for the Vercel frontend origin. Replace Flask's localhost-only checks with hosted-origin validation and the new authorization checks. Configure `KAGGLE_USERNAME` with either `KAGGLE_API_TOKEN` or the legacy `KAGGLE_KEY` on the API host as secrets.
5. Configure a public HTTPS API base URL in the frontend. Point all job, status, log, and video requests there. The result video and download link also need to resolve against that base URL. Upload directly from the browser to the API or to private object storage using signed uploads. The default Vercel Function payload limit is 4.5 MB, and FieldTrack accepts videos up to 100 MB. For a hosted API receiving uploads directly, configure its proxy to accept the expected file size.
6. Verify the deployed workflow with a test clip. Check upload, target selection, queued and running logs, playback, download, and the metrics panel. Refresh during a run to verify that status and output remain available. Check that a second account cannot access the first account's jobs.

References: [Vercel Python runtime](https://vercel.com/docs/functions/runtimes/python), [Vercel Function payload limits](https://vercel.com/docs/errors/function_payload_too_large), [direct browser uploads with Vercel Blob](https://vercel.com/docs/vercel-blob/client-upload).
