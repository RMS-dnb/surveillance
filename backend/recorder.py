import cv2
import os
import time
import threading
import logging
from datetime import datetime
from typing import Optional, List
from dataclasses import dataclass


@dataclass
class RecordingInfo:
    filename: str
    filepath: str
    start_time: float
    cam_id: str = ""
    end_time: Optional[float] = None
    duration: float = 0.0
    trigger: str = "motion"
    threat_level: int = 0
    file_size_mb: float = 0.0
    frame_count: int = 0


class Recorder:
    def __init__(self, config, cam_id: str = ""):
        self.config   = config
        self.cam_id   = cam_id
        self.logger   = logging.getLogger(f"Recorder[{cam_id or 'default'}]")

        self.is_recording = False
        self.current_recording: Optional[RecordingInfo] = None
        self.video_writer: Optional[cv2.VideoWriter] = None
        self.recording_history: List[RecordingInfo] = []
        self.lock = threading.Lock()
        self._frame_count = 0

        # Resolution from camera config or global fallback
        cam_cfg = config.get_camera(cam_id) if cam_id else None
        self._width  = cam_cfg.width  if cam_cfg else config.FRAME_WIDTH
        self._height = cam_cfg.height if cam_cfg else config.FRAME_HEIGHT
        self._fps    = cam_cfg.fps    if cam_cfg else config.FPS

    def start_recording(self, trigger="motion", threat_level=0,
                        pre_buffer=None) -> Optional[RecordingInfo]:
        with self.lock:
            if self.is_recording:
                return self.current_recording

            ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
            cam_part = f"_{self.cam_id}" if self.cam_id else ""

            # Try multiple codecs — mp4v often doesn't play in browsers
            # avc1/H264 works best, fall back to XVID .avi if needed
            codecs_to_try = [
                ('avc1', 'mp4'),    # H264 mp4 — plays everywhere
                ('mp4v', 'mp4'),    # MPEG-4 mp4
                ('XVID', 'avi'),    # Xvid AVI fallback
            ]

            writer = None
            final_ext = 'mp4'

            for codec_str, ext in codecs_to_try:
                filename = f"rec{cam_part}_{ts}_{trigger}.{ext}"
                filepath = os.path.join(self.config.RECORDINGS_DIR, filename)

                fourcc = cv2.VideoWriter_fourcc(*codec_str)
                w = writer = cv2.VideoWriter(
                    filepath, fourcc, float(self._fps),
                    (int(self._width), int(self._height))
                )

                if w.isOpened():
                    final_ext = ext
                    self.logger.info(
                        f"Using codec {codec_str} ({ext}) "
                        f"@ {self._width}x{self._height} {self._fps}fps"
                    )
                    break
                else:
                    w.release()
                    # Remove the failed file
                    if os.path.exists(filepath):
                        os.remove(filepath)
                    writer = None

            if writer is None or not writer.isOpened():
                self.logger.error("All codecs failed!")
                return None

            self.video_writer = writer

            self.current_recording = RecordingInfo(
                filename=filename,
                filepath=filepath,
                start_time=time.time(),
                cam_id=self.cam_id,
                trigger=trigger,
                threat_level=threat_level
            )

            # Write pre-buffer frames
            if pre_buffer:
                for _, frame in pre_buffer:
                    resized = self._ensure_size(frame)
                    self.video_writer.write(resized)
                    self._frame_count += 1

            self.is_recording = True
            self.logger.info(f"Recording started: {filename}")
            return self.current_recording

    def write_frame(self, frame):
        with self.lock:
            if not self.is_recording or self.video_writer is None:
                return

            resized = self._ensure_size(frame)
            self.video_writer.write(resized)
            self._frame_count += 1

            # Check max duration
            elapsed = time.time() - self.current_recording.start_time
            if elapsed > self.config.MAX_RECORDING_MINUTES * 60:
                self.logger.info("Max duration, splitting")
                self._stop_internal()

    def _ensure_size(self, frame) -> 'np.ndarray':
        """Make sure frame matches recorder dimensions."""
        h, w = frame.shape[:2]
        if w != self._width or h != self._height:
            return cv2.resize(frame, (int(self._width), int(self._height)))
        return frame

    def stop_recording(self) -> Optional[RecordingInfo]:
        with self.lock:
            return self._stop_internal()

    def _stop_internal(self) -> Optional[RecordingInfo]:
        if not self.is_recording:
            return None

        if self.video_writer:
            self.video_writer.release()
            self.video_writer = None

        self.is_recording = False

        rec = self.current_recording
        if rec is None:
            return None

        rec.end_time    = time.time()
        rec.duration    = rec.end_time - rec.start_time
        rec.frame_count = self._frame_count
        self._frame_count = 0

        if os.path.exists(rec.filepath):
            rec.file_size_mb = round(
                os.path.getsize(rec.filepath) / (1024 * 1024), 2)

        self.recording_history.append(rec)
        self.current_recording = None

        self.logger.info(
            f"Recording stopped: {rec.filename} "
            f"({rec.duration:.1f}s, {rec.file_size_mb} MB, "
            f"{rec.frame_count} frames)"
        )
        self._check_storage()
        return rec

    def save_snapshot(self, frame, label="") -> str:
        ts       = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        cam_part = f"_{self.cam_id}" if self.cam_id else ""
        filename = f"snap{cam_part}_{ts}_{label}.jpg"
        filepath = os.path.join(self.config.SNAPSHOTS_DIR, filename)
        cv2.imwrite(filepath, frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        self.logger.info(f"Snapshot: {filename}")
        return filepath

    def _check_storage(self):
        total, files = 0, []
        for f in os.listdir(self.config.RECORDINGS_DIR):
            fp = os.path.join(self.config.RECORDINGS_DIR, f)
            if os.path.isfile(fp):
                sz = os.path.getsize(fp)
                total += sz
                files.append((fp, os.path.getmtime(fp), sz))

        max_bytes = self.config.MAX_STORAGE_GB * 1024 ** 3
        if total > max_bytes:
            files.sort(key=lambda x: x[1])
            while total > max_bytes * 0.8 and files:
                fp, _, sz = files.pop(0)
                os.remove(fp)
                total -= sz
                self.logger.info(f"Removed old: {fp}")

    def get_recordings(self, cam_id_filter: str = "") -> List[dict]:
        recs = []
        for f in sorted(os.listdir(self.config.RECORDINGS_DIR), reverse=True):
            if cam_id_filter and cam_id_filter not in f:
                continue
            fp = os.path.join(self.config.RECORDINGS_DIR, f)
            if os.path.isfile(fp):
                recs.append({
                    'filename': f,
                    'size_mb':  round(os.path.getsize(fp) / (1024*1024), 2),
                    'created':  datetime.fromtimestamp(
                                    os.path.getctime(fp)).isoformat(),
                    'cam_id':   self._extract_cam_id(f),
                })
        return recs

    def _extract_cam_id(self, filename: str) -> str:
        # rec_cam_0_20240101_120000_motion.mp4
        name = filename.rsplit('.', 1)[0]  # strip extension
        parts = name.split('_')
        if len(parts) >= 3 and parts[0] == 'rec':
            return parts[1] + '_' + parts[2]
        return ""

    def get_storage_info(self) -> dict:
        total, count = 0, 0
        for f in os.listdir(self.config.RECORDINGS_DIR):
            fp = os.path.join(self.config.RECORDINGS_DIR, f)
            if os.path.isfile(fp):
                total += os.path.getsize(fp)
                count += 1
        max_b = self.config.MAX_STORAGE_GB * 1024 ** 3
        return {
            'used_mb':       round(total / (1024*1024), 2),
            'used_gb':       round(total / (1024**3), 3),
            'max_gb':        self.config.MAX_STORAGE_GB,
            'usage_percent': round(total / max_b * 100, 1) if max_b else 0,
            'file_count':    count,
        }