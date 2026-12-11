"""Persistent local SAMURAI worker for FieldTrack."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from kaggle_worker import TargetError, add_memory_filter, load_predictor, process


class LocalWorker:
    def __init__(self, model_dir):
        self.model_dir = Path(model_dir).resolve()
        self.predictor = None
        self.detector = None
        self.processor = None
        self.error = None

    def warm_up(self):
        import torch

        if self.predictor is not None:
            return
        if not torch.cuda.is_available():
            raise RuntimeError("Install CUDA-enabled PyTorch to use the local GPU.")
        repository = self.model_dir / "samurai"
        checkpoint = self.model_dir / "sam2.1_hiera_tiny.pt"
        if not checkpoint.is_file() or not (repository / "sam2/sam2").is_dir():
            raise RuntimeError("The local SAMURAI source or Tiny checkpoint is missing.")
        add_memory_filter(repository)
        source = str(repository / "sam2")
        if source not in sys.path:
            sys.path.insert(0, source)
        torch.set_num_threads(min(torch.get_num_threads(), 6))
        self.predictor = load_predictor(checkpoint)
        self.error = None

    def warm_in_background(self):
        try:
            self.warm_up()
        except Exception as error:
            self.error = str(error)

    def detect(self, frame, prompt):
        import cv2
        import torch
        from PIL import Image
        from transformers import Owlv2ForObjectDetection, Owlv2Processor

        if self.detector is None:
            model_id = "google/owlv2-base-patch16-ensemble"
            cache = self.model_dir / "transformers"
            self.processor = Owlv2Processor.from_pretrained(model_id, cache_dir=cache)
            self.detector = Owlv2ForObjectDetection.from_pretrained(model_id, cache_dir=cache).eval()
        height, width = frame.shape[:2]
        image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        inputs = self.processor(text=[[prompt]], images=image, return_tensors="pt")
        with torch.inference_mode():
            detections = self.processor.post_process_grounded_object_detection(
                outputs=self.detector(**inputs), target_sizes=[(height, width)], threshold=0.15,
            )[0]
        if not len(detections["scores"]):
            raise TargetError("No matching object in the first frame. Try a simpler description or draw a box.")
        return detections["boxes"][int(detections["scores"].argmax())].cpu().numpy()

    def track(self, folder, settings, log):
        from imageio_ffmpeg import get_ffmpeg_exe

        started = perf_counter()
        warm_model = self.predictor is not None
        log("Reusing the loaded SAMURAI model." if warm_model else "Loading SAMURAI on the local GPU.")
        self.warm_up()
        if settings["mode"] == "text" and self.detector is None:
            log("Preparing the text detector. Its weights are cached after the first use.")
        with TemporaryDirectory(prefix="track-", dir=folder) as scratch:
            report = process(
                Path(scratch), folder / "input", settings, predictor=self.predictor,
                detect=self.detect, ffmpeg=get_ffmpeg_exe(), output=folder / "tracked.mp4",
                log=log, use_jpegs=True,
            )
        return {**report, "warm_model": warm_model, "worker_seconds": round(perf_counter() - started, 2)}
