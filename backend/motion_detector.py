import cv2
import numpy as np
from collections import deque
from dataclasses import dataclass, field
from typing import List, Tuple, Optional
import time


@dataclass
class MotionEvent:
    timestamp: float
    contours: list
    bounding_boxes: List[Tuple[int, int, int, int]]
    total_motion_area: int
    motion_percentage: float
    center_points: List[Tuple[int, int]]


class MotionDetector:
    def __init__(self, config):
        self.config = config
        self.background_subtractor = cv2.createBackgroundSubtractorMOG2(
            history=500,
            varThreshold=50,
            detectShadows=True
        )
        self.frame_buffer = deque(maxlen=config.PRE_RECORD_SECONDS * config.FPS)
        self.motion_history = deque(maxlen=60)  # Last 60 motion events
        self.is_motion_detected = False
        self.motion_start_time = None
        self.last_motion_time = None
        self.total_frame_area = None
        self.tracking_points = {}
        self.next_track_id = 0

    def detect(self, frame: np.ndarray) -> Optional[MotionEvent]:
        """Main motion detection pipeline."""
        if self.total_frame_area is None:
            self.total_frame_area = frame.shape[0] * frame.shape[1]

        # Store frame in buffer for pre-recording
        self.frame_buffer.append((time.time(), frame.copy()))

        # Preprocess
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        blurred = cv2.GaussianBlur(
            gray,
            (self.config.MOTION_BLUR_KERNEL, self.config.MOTION_BLUR_KERNEL),
            0
        )

        # Apply background subtraction
        fg_mask = self.background_subtractor.apply(blurred)

        # Remove shadows (shadows are marked as 127 in MOG2)
        _, fg_mask = cv2.threshold(fg_mask, 200, 255, cv2.THRESH_BINARY)

        # Morphological operations to clean up
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_CLOSE, kernel, iterations=2)
        fg_mask = cv2.morphologyEx(fg_mask, cv2.MORPH_OPEN, kernel, iterations=1)
        fg_mask = cv2.dilate(fg_mask, kernel, iterations=2)

        # Find contours
        contours, _ = cv2.findContours(
            fg_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )

        # Filter by area
        significant_contours = [
            c for c in contours
            if cv2.contourArea(c) > self.config.MIN_CONTOUR_AREA
        ]

        if not significant_contours:
            if self.is_motion_detected:
                # Check if post-motion timeout has passed
                if (self.last_motion_time and
                        time.time() - self.last_motion_time > self.config.POST_RECORD_SECONDS):
                    self.is_motion_detected = False
                    self.motion_start_time = None
            return None

        # Calculate bounding boxes and centers
        bounding_boxes = []
        center_points = []
        total_area = 0

        for contour in significant_contours:
            x, y, w, h = cv2.boundingRect(contour)
            bounding_boxes.append((x, y, w, h))
            center_points.append((x + w // 2, y + h // 2))
            total_area += cv2.contourArea(contour)

        motion_percentage = (total_area / self.total_frame_area) * 100

        # Update state
        now = time.time()
        if not self.is_motion_detected:
            self.motion_start_time = now
        self.is_motion_detected = True
        self.last_motion_time = now

        event = MotionEvent(
            timestamp=now,
            contours=significant_contours,
            bounding_boxes=bounding_boxes,
            total_motion_area=total_area,
            motion_percentage=round(motion_percentage, 2),
            center_points=center_points
        )

        self.motion_history.append(event)
        return event

    def get_motion_mask(self, frame: np.ndarray) -> np.ndarray:
        """Return the foreground mask for visualization."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        blurred = cv2.GaussianBlur(
            gray,
            (self.config.MOTION_BLUR_KERNEL, self.config.MOTION_BLUR_KERNEL),
            0
        )
        return self.background_subtractor.apply(blurred)

    def get_pre_record_buffer(self):
        """Return buffered frames for pre-recording."""
        return list(self.frame_buffer)

    def get_motion_duration(self) -> float:
        """How long current motion has been active."""
        if self.motion_start_time:
            return time.time() - self.motion_start_time
        return 0.0

    def get_motion_frequency(self, seconds: int = 60) -> int:
        """Number of motion events in the last N seconds."""
        cutoff = time.time() - seconds
        return sum(1 for e in self.motion_history if e.timestamp > cutoff)

    def draw_motion(self, frame: np.ndarray, event: MotionEvent) -> np.ndarray:
        """Draw motion indicators on frame."""
        annotated = frame.copy()

        for (x, y, w, h) in event.bounding_boxes:
            cv2.rectangle(annotated, (x, y), (x + w, y + h), (0, 255, 0), 2)

        for (cx, cy) in event.center_points:
            cv2.circle(annotated, (cx, cy), 5, (0, 0, 255), -1)

        # Motion info overlay
        cv2.putText(
            annotated,
            f"Motion: {event.motion_percentage:.1f}% | Objects: {len(event.bounding_boxes)}",
            (10, 30),
            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2
        )

        return annotated