import cv2
import time
import threading
import logging
import numpy as np
from datetime import datetime
from typing import Optional

from motion_detector import MotionDetector
from threat_analyzer import ThreatAnalyzer
from recorder import Recorder
from alert_manager import AlertManager
from night_vision import NightVision


class CameraInstance:
    def __init__(self, cam_cfg, global_config, alert_manager: AlertManager,
                 on_alert_cb=None):
        self.cfg          = cam_cfg
        self.gcfg         = global_config
        self.id           = cam_cfg.id
        self.name         = cam_cfg.name
        self.location     = cam_cfg.location
        self.alert_mgr    = alert_manager
        self.on_alert_cb  = on_alert_cb

        self.logger = logging.getLogger(f"Camera[{self.id}]")

        # Sub-components — each camera gets its own
        self.motion   = MotionDetector(global_config)
        self.threat   = ThreatAnalyzer(global_config)
        self.recorder = Recorder(global_config, cam_id=self.id)
        self.nv       = NightVision()

        # Camera hardware state
        self.cap:             Optional[cv2.VideoCapture] = None
        self.is_running:      bool  = False
        self.actual_width:    int   = cam_cfg.width
        self.actual_height:   int   = cam_cfg.height
        self.actual_fps:      float = float(cam_cfg.fps)

        # Runtime state
        self.is_armed:        bool  = cam_cfg.armed
        self.nv_enabled:      bool  = False
        self.manual_recording:bool  = False
        self.latest_frame:    Optional[np.ndarray] = None
        self.frame_lock:      threading.Lock = threading.Lock()
        self.current_threat   = None
        self.current_persons  = []
        self.frame_count:     int   = 0

        # FPS tracking
        self.fps:             float = 0.0
        self._fps_count:      int   = 0
        self._fps_time:       float = time.time()

        # Timers and threads
        self._post_timer:     Optional[threading.Timer] = None
        self._thread:         Optional[threading.Thread] = None

        # Stats
        self.connect_time:    Optional[float] = None
        self.error_count:     int = 0
        self.reconnect_count: int = 0
        self.status:          str = "stopped"

    # ═══════════════════════════════════════
    # LIFECYCLE
    # ═══════════════════════════════════════

    def start(self) -> bool:
        if self.is_running:
            return True
        self.is_running = True
        self.status = "connecting"
        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name=f"Cam-{self.id}"
        )
        self._thread.start()
        self.logger.info("Camera thread started")
        return True

    def stop(self):
        self.is_running = False
        self._cancel_post_timer()
        if self.recorder.is_recording:
            self.recorder.stop_recording()
        if self.cap:
            self.cap.release()
            self.cap = None
        self.status = "stopped"
        self.logger.info("Camera stopped")

    # ═══════════════════════════════════════
    # CAMERA LOOP — runs in its own thread
    # ═══════════════════════════════════════

    def _loop(self):
        """
        Keeps trying to open the camera.
        If it disconnects it waits 5 seconds and tries again.
        This means IP cameras and phones can reconnect automatically.
        """
        while self.is_running:

            # Try to open the camera
            if not self._open_camera():
                self.logger.warning("Could not open camera — retrying in 5s")
                self.status = "error"
                self.error_count += 1
                time.sleep(5)
                continue

            # Camera opened successfully
            self.status = "running"
            self.connect_time = time.time()
            self.logger.info(
                f"Connected — {self.actual_width}x{self.actual_height} "
                f"@ {self.actual_fps:.0f}fps"
            )

            # Read frames until something goes wrong
            while self.is_running:
                ret, frame = self.cap.read()

                if not ret:
                    self.logger.warning("Lost frame — reconnecting")
                    self.error_count += 1
                    self.reconnect_count += 1
                    self.status = "connecting"
                    break

                # Process the frame
                processed = self._process(frame)

                # Store it so the stream generator can grab it
                with self.frame_lock:
                    self.latest_frame = processed

            # Release before trying to reconnect
            if self.cap:
                self.cap.release()
                self.cap = None

        self.status = "stopped"

    def _open_camera(self) -> bool:
        """
        Opens the camera hardware or stream URL.
        Reads back the actual resolution the camera is using.
        """
        try:
            # Use URL if provided, otherwise use device index number
            source = self.cfg.source if self.cfg.source else self.cfg.index
            cap = cv2.VideoCapture(source)

            # For local USB cameras we can request a resolution
            # IP cameras ignore these and use their own settings
            if not self.cfg.source:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH,  self.cfg.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.cfg.height)
                cap.set(cv2.CAP_PROP_FPS,          self.cfg.fps)

            # Reduce buffer so we always get the latest frame
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

            if not cap.isOpened():
                return False

            # Read what resolution the camera actually gave us
            # This may differ from what we asked for
            self.actual_width  = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            self.actual_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            self.actual_fps    = cap.get(cv2.CAP_PROP_FPS) or float(self.cfg.fps)

            # Tell the recorder the real dimensions so videos come out right
            self.recorder._width  = self.actual_width
            self.recorder._height = self.actual_height
            self.recorder._fps    = self.actual_fps

            self.cap = cap
            return True

        except Exception as e:
            self.logger.error(f"Open camera error: {e}")
            return False

    # ═══════════════════════════════════════
    # FRAME PROCESSING
    # ═══════════════════════════════════════

    def _process(self, frame: np.ndarray) -> np.ndarray:
        """
        Everything that happens to each frame in order:
        1.  Make a copy to draw on
        2.  Calculate FPS
        3.  If disarmed — just return with disarmed label
        4.  Motion detection
        5.  Threat analysis (every 3rd frame to save CPU)
        6.  Auto recording logic
        7.  Alert logic
        8.  Draw overlays
        9.  Write to recorder
        10. Apply night vision if enabled
        11. Return finished frame
        """
        annotated = frame.copy()
        now = time.time()

        # ── FPS counter ──
        self._fps_count += 1
        if now - self._fps_time >= 1.0:
            self.fps      = self._fps_count / (now - self._fps_time)
            self._fps_count = 0
            self._fps_time  = now

        h, w = annotated.shape[:2]

        # ── Timestamp and camera name burned into frame ──
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cv2.putText(
            annotated,
            f"{self.name}  {ts}",
            (8, h - 12),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5, (200, 200, 200), 1
        )

        # ── If disarmed just show label and return early ──
        if not self.is_armed:
            cv2.putText(
                annotated, "DISARMED",
                (w // 2 - 70, 40),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.0, (100, 100, 100), 2
            )
            # Still apply night vision if enabled
            if self.nv_enabled:
                annotated = self.nv.process(annotated)
                cv2.putText(annotated, "NV", (10, 22),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.7, (0, 255, 0), 2)
            return annotated

        # ── Motion detection ──
        motion_event = self.motion.detect(frame)
        if motion_event:
            annotated = self.motion.draw_motion(annotated, motion_event)

        # ── Threat analysis every 3rd frame ──
        # Doing it every frame would use too much CPU
        self.frame_count += 1
        if self.frame_count % 3 == 0:

            # Temporarily set zones for this specific camera
            zones     = self.gcfg.get_zones(self.id)
            old_zones = self.gcfg.RESTRICTED_ZONES
            self.gcfg.RESTRICTED_ZONES = zones if isinstance(zones, list) else []

            threat = self.threat.analyze(frame, motion_event)
            self.current_threat  = threat
            self.current_persons = self.threat.last_persons

            # Restore global zones
            self.gcfg.RESTRICTED_ZONES = old_zones

            # ── Auto recording ──
            if motion_event and threat.level >= 1:
                if not self.recorder.is_recording and not self.manual_recording:
                    pre_buf = self.motion.get_pre_record_buffer()
                    self.recorder.start_recording(
                        trigger="motion_threat",
                        threat_level=threat.level,
                        pre_buffer=pre_buf
                    )
                    self._cancel_post_timer()

            elif self.recorder.is_recording and not self.manual_recording:
                # No motion — start countdown to stop recording
                if not self._post_timer:
                    self._post_timer = threading.Timer(
                        self.gcfg.POST_RECORD_SECONDS,
                        self._stop_auto_rec
                    )
                    self._post_timer.start()

            # ── Alert check ──
            alert = self.alert_mgr.check_and_alert(
                threat, frame, self.recorder, cam_id=self.id
            )
            if alert and self.on_alert_cb:
                self.on_alert_cb(self.id, alert)

        # ── Draw threat overlay ──
        if self.current_threat:
            annotated = self.threat.draw_threats(
                annotated, self.current_threat, self.current_persons
            )

        # ── Write frame to recording ──
        if self.recorder.is_recording:
            self.recorder.write_frame(annotated)

        # ── FPS display ──
        cv2.putText(
            annotated,
            f"{self.fps:.0f}fps",
            (8, h - 28),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45, (0, 200, 0), 1
        )

        # ── Recording indicator dot ──
        if self.recorder.is_recording and int(now * 2) % 2 == 0:
            cv2.circle(annotated, (w - 20, 20), 7, (0, 0, 255), -1)
            cv2.putText(
                annotated, "REC",
                (w - 60, 25),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55, (0, 0, 255), 2
            )

        # ── Night vision — applied last so it covers everything ──
        if self.nv_enabled:
            annotated = self.nv.process(annotated)
            # NV indicator stays green and readable
            cv2.putText(
                annotated, "NV",
                (10, 22),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7, (0, 255, 0), 2
            )

        return annotated

    # ═══════════════════════════════════════
    # HELPERS
    # ═══════════════════════════════════════

    def _stop_auto_rec(self):
        self.recorder.stop_recording()
        self._post_timer = None
        self.logger.info("Auto recording stopped")

    def _cancel_post_timer(self):
        if self._post_timer:
            self._post_timer.cancel()
            self._post_timer = None

    # ═══════════════════════════════════════
    # PUBLIC METHODS
    # ═══════════════════════════════════════

    def get_frame_jpeg(self, quality: int = 75) -> bytes:
        """
        Returns the latest frame as a JPEG byte string.
        If no frame yet shows a placeholder image.
        """
        with self.frame_lock:
            frame = self.latest_frame

        if frame is None:
            # Black placeholder with text
            ph = np.zeros((480, 640, 3), dtype=np.uint8)
            cv2.putText(
                ph, self.name,
                (20, 200),
                cv2.FONT_HERSHEY_SIMPLEX, 1.0, (60, 60, 60), 2
            )
            cv2.putText(
                ph, "Connecting...",
                (20, 250),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (60, 60, 60), 1
            )
            _, buf = cv2.imencode('.jpg', ph)
        else:
            _, buf = cv2.imencode(
                '.jpg', frame,
                [cv2.IMWRITE_JPEG_QUALITY, quality]
            )

        return buf.tobytes()

    def get_status(self) -> dict:
        """
        Returns everything the frontend needs to know
        about this camera as a dictionary.
        """
        t      = self.current_threat
        uptime = round(time.time() - self.connect_time, 0) \
                 if self.connect_time else 0

        return {
            'id':            self.id,
            'name':          self.name,
            'location':      self.location,
            'status':        self.status,
            'armed':         self.is_armed,
            'nv_enabled':    self.nv_enabled,
            'recording':     self.recorder.is_recording,
            'fps':           round(self.fps, 1),
            'resolution':    f"{self.actual_width}x{self.actual_height}",
            'uptime_s':      uptime,
            'error_count':   self.error_count,
            'reconnects':    self.reconnect_count,
            'motion':        self.motion.is_motion_detected,
            'motion_dur':    round(self.motion.get_motion_duration(), 1),
            'motion_freq':   self.motion.get_motion_frequency(),
            'storage':       self.recorder.get_storage_info(),
            'threat': {
                'level':        t.level,
                'name':         t.level_name,
                'reasons':      t.reasons,
                'confidence':   t.confidence,
                'person_count': t.person_count,
            } if t else None,
        }