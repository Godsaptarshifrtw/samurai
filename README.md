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

The hosted version uses Vercel Functions to submit jobs and check their status. The browser previews videos from the device and uploads directly to private Blob storage when the user presses **Run tracking**. The Python function forwards the video to a private Kaggle dataset and starts SAMURAI. The browser polls for status, and the finished video uses Kaggle's signed download URL. The local Flask server is used only when running FieldTrack on a computer.

1. Import this repository in Vercel with the repository root as the project root. The checked-in Vercel configuration builds the interface and deploys both API functions.
2. Create and connect a **private** Vercel Blob store. Make its `BLOB_READ_WRITE_TOKEN` available to the deployment.
3. Set `KAGGLE_USERNAME` and either `KAGGLE_API_TOKEN` or `KAGGLE_KEY` in Vercel's server-side environment variables. Generate a separate high-entropy `FIELDTRACK_SESSION_SECRET` and choose a strong `FIELDTRACK_ACCESS_CODE` to share with invited users. Treat the access code as a password. Jobs are scoped to the browser session that submitted them.
4. Deploy, open the site, enter the access code, and submit a short test video. Confirm that the result plays, downloads, and displays Kaggle's available report and logs. The upload limit is 100 MB. Kaggle's GPU queue still applies.

Blob inputs remain private in the connected store. Kaggle inputs and outputs remain private in the Kaggle account. Manage stored uploads and results in those services when they are no longer needed. Keep credentials and uploaded footage out of Git.

References: [Vercel Python runtime](https://vercel.com/docs/functions/runtimes/python), [private Blob storage](https://vercel.com/docs/vercel-blob/private-storage), [direct browser uploads](https://vercel.com/docs/vercel-blob/client-upload).
