import os
from dataclasses import dataclass, field
from typing import List


@dataclass
class CameraConfig:
    """Config for a single camera."""
    id: str
    index: int = 0
    source: str = ""
    name: str = "Camera"
    enabled: bool = True
    width: int = 1280
    height: int = 720
    fps: int = 30
    armed: bool = True
    location: str = ""


@dataclass
class SurveillanceConfig:

    # ── Cameras ──
    CAMERAS: List[CameraConfig] = field(default_factory=lambda: [
        CameraConfig(id="cam_0", index=0, name="Camera 1", location="Main"),
        # Add more cameras here:
        # CameraConfig(id="cam_1", index=1, name="Camera 2", location="Back"),
        # CameraConfig(id="ip_1", source="rtsp://user:pass@192.168.1.100:554/stream", name="IP Cam"),
    ])

    # ── Global defaults (used by MotionDetector / Recorder fallbacks) ──
    # These mirror the first camera's settings as a fallback
    CAMERA_INDEX: int = 0
    FRAME_WIDTH: int = 1280
    FRAME_HEIGHT: int = 720
    FPS: int = 30

    # ── Motion detection ──
    MOTION_BLUR_KERNEL: int = 21
    MIN_CONTOUR_AREA: int = 5000
    MOTION_THRESHOLD: int = 25

    # ── Threat analysis ──
    THREAT_LEVELS: dict = field(default_factory=lambda: {
        0: "NO_THREAT",
        1: "LOW",
        2: "MEDIUM",
        3: "HIGH",
        4: "CRITICAL"
    })
    PERSON_DETECTION_CONFIDENCE: float = 0.5
    LOITERING_TIME_SECONDS: int = 30
    RESTRICTED_HOURS_START: int = 22
    RESTRICTED_HOURS_END: int = 6

    # ── Recording ──
    RECORDINGS_DIR: str = "recordings"
    SNAPSHOTS_DIR: str = "snapshots"
    LOGS_DIR: str = "logs"
    RECORDING_FORMAT: str = "mp4"
    PRE_RECORD_SECONDS: int = 5
    POST_RECORD_SECONDS: int = 10
    MAX_RECORDING_MINUTES: int = 30
    MAX_STORAGE_GB: float = 50.0

    # ── Alerts ──
    ALERT_COOLDOWN_SECONDS: int = 60
    ENABLE_EMAIL_ALERT: bool = False
    ALERT_EMAIL: str = ""
    SMTP_SERVER: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASS: str = ""

    # ── Zones (dict keyed by camera id) ──
    RESTRICTED_ZONES: dict = field(default_factory=dict)

    # ── Web server ──
    HOST: str = "0.0.0.0"
    PORT: int = 5000
    SECRET_KEY: str = "change-this-secret"

    def __post_init__(self):
        os.makedirs(self.RECORDINGS_DIR, exist_ok=True)
        os.makedirs(self.SNAPSHOTS_DIR, exist_ok=True)
        os.makedirs(self.LOGS_DIR, exist_ok=True)

        # Keep global FPS/WIDTH/HEIGHT in sync with first camera
        if self.CAMERAS:
            self.FPS          = self.CAMERAS[0].fps
            self.FRAME_WIDTH  = self.CAMERAS[0].width
            self.FRAME_HEIGHT = self.CAMERAS[0].height

    def get_camera(self, cam_id: str):
        for c in self.CAMERAS:
            if c.id == cam_id:
                return c
        return None

    def get_zones(self, cam_id: str):
        return self.RESTRICTED_ZONES.get(cam_id, [])

    def set_zones(self, cam_id: str, zones: list):
        self.RESTRICTED_ZONES[cam_id] = zones


config = SurveillanceConfig()