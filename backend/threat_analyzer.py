import cv2
import numpy as np
from datetime import datetime
from dataclasses import dataclass
from typing import List, Optional, Dict
from collections import defaultdict
import time
import logging


@dataclass
class ThreatAssessment:
    level: int
    level_name: str
    reasons: List[str]
    confidence: float
    person_count: int
    is_restricted_hours: bool
    in_restricted_zone: bool
    loitering_detected: bool
    rapid_movement: bool
    timestamp: float


class ThreatAnalyzer:
    def __init__(self, config):
        self.config = config
        self.logger = logging.getLogger("ThreatAnalyzer")

        # HOG person detector
        self.hog = cv2.HOGDescriptor()
        self.hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

        # State
        self.last_persons: List[tuple] = []
        self.previous_centers: List[tuple] = []
        self.loitering_tracker: Dict[str, float] = defaultdict(float)
        self.threat_history: List[ThreatAssessment] = []

    # ── Public API ──

    def analyze(self, frame: np.ndarray, motion_event=None) -> ThreatAssessment:
        reasons = []
        threat_score = 0
        now = time.time()

        # 1. Person detection
        persons = self._detect_persons(frame)
        self.last_persons = persons
        person_count = len(persons)

        if person_count > 0:
            reasons.append(f"{person_count} person(s) detected")
            threat_score += 1
        if person_count > 3:
            reasons.append("Crowd detected (>3 people)")
            threat_score += 1

        # 2. Restricted hours
        hour = datetime.now().hour
        restricted = (
            hour >= self.config.RESTRICTED_HOURS_START or
            hour < self.config.RESTRICTED_HOURS_END
        )
        if restricted and person_count > 0:
            reasons.append("Activity during restricted hours")
            threat_score += 1

        # 3. Restricted zone
        in_zone = False
        if self.config.RESTRICTED_ZONES and persons:
            in_zone = self._check_restricted_zones(persons, frame.shape)
            if in_zone:
                reasons.append("Person in restricted zone!")
                threat_score += 1

        # 4. Loitering
        loitering = self._check_loitering(persons, now)
        if loitering:
            reasons.append(f"Loitering >{self.config.LOITERING_TIME_SECONDS}s")
            threat_score += 1

        # 5. Rapid movement
        rapid = False
        if motion_event:
            rapid = self._check_rapid_movement(motion_event)
            if rapid:
                reasons.append("Rapid/erratic movement")
                threat_score += 1

        # 6. Large motion coverage
        if motion_event and motion_event.motion_percentage > 25:
            reasons.append(f"Large motion area ({motion_event.motion_percentage:.1f}%)")
            threat_score += 1

        if not reasons:
            reasons.append("No threats detected")

        level = min(threat_score, 4)
        level_name = self.config.THREAT_LEVELS.get(level, "UNKNOWN")

        assessment = ThreatAssessment(
            level=level,
            level_name=level_name,
            reasons=reasons,
            confidence=round(min(threat_score / 4.0, 1.0), 2),
            person_count=person_count,
            is_restricted_hours=restricted,
            in_restricted_zone=in_zone,
            loitering_detected=loitering,
            rapid_movement=rapid,
            timestamp=now
        )

        self.threat_history.append(assessment)
        if len(self.threat_history) > 1000:
            self.threat_history = self.threat_history[-500:]

        return assessment

    def draw_threats(self, frame: np.ndarray,
                     assessment: ThreatAssessment,
                     persons: List[tuple] = None) -> np.ndarray:
        out = frame.copy()
        h, w = out.shape[:2]

        COLORS = {
            0: (0, 200, 80),
            1: (0, 200, 255),
            2: (0, 140, 255),
            3: (0, 60, 255),
            4: (0, 0, 200),
        }
        color = COLORS.get(assessment.level, (255, 255, 255))

        # Top banner
        overlay = out.copy()
        cv2.rectangle(overlay, (0, 0), (w, 85), (0, 0, 0), -1)
        cv2.addWeighted(overlay, 0.65, out, 0.35, 0, out)

        cv2.putText(out, f"THREAT: {assessment.level_name}",
                    (12, 38), cv2.FONT_HERSHEY_SIMPLEX, 1.1, color, 2)
        info = (f"Persons: {assessment.person_count}  |  "
                f"Confidence: {assessment.confidence:.0%}  |  "
                f"{'RESTRICTED HRS' if assessment.is_restricted_hours else ''}")
        cv2.putText(out, info,
                    (12, 68), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1)

        # Person bounding boxes
        if persons:
            for (px, py, pw, ph, conf) in persons:
                cv2.rectangle(out, (px, py), (px + pw, py + ph), (255, 80, 0), 2)
                cv2.putText(out, f"Person {conf:.0%}",
                            (px, py - 8), cv2.FONT_HERSHEY_SIMPLEX,
                            0.5, (255, 80, 0), 1)

        # Restricted zones
        for zone in self.config.RESTRICTED_ZONES:
            zx = int(zone['x'] / 100 * w)
            zy = int(zone['y'] / 100 * h)
            zw = int(zone['w'] / 100 * w)
            zh = int(zone['h'] / 100 * h)
            cv2.rectangle(out, (zx, zy), (zx + zw, zy + zh), (0, 0, 255), 2)
            cv2.putText(out, zone.get('name', 'RESTRICTED'),
                        (zx + 4, zy + 18),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 1)

        # Bottom reasons strip
        reasons_h = len(assessment.reasons) * 22 + 8
        overlay2 = out.copy()
        cv2.rectangle(overlay2, (0, h - reasons_h), (w, h), (0, 0, 0), -1)
        cv2.addWeighted(overlay2, 0.65, out, 0.35, 0, out)

        for i, reason in enumerate(assessment.reasons):
            cv2.putText(out, f"• {reason}",
                        (10, h - reasons_h + 18 + i * 22),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)

        # Red border flash for high threats
        if assessment.level >= 3:
            thickness = 5
            cv2.rectangle(out, (0, 0), (w - 1, h - 1), color, thickness)

        return out

    # ── Private helpers ──

    def _detect_persons(self, frame: np.ndarray) -> List[tuple]:
        scale = 0.5
        small = cv2.resize(frame, None, fx=scale, fy=scale)

        boxes, weights = self.hog.detectMultiScale(
            small,
            winStride=(8, 8),
            padding=(4, 4),
            scale=1.05,
        )

        persons = []
        if len(boxes) == 0:
            return persons

        for (x, y, bw, bh), w in zip(boxes, weights):
            conf = float(w[0]) if hasattr(w, '__len__') else float(w)
            if conf > self.config.PERSON_DETECTION_CONFIDENCE:
                persons.append((
                    int(x / scale), int(y / scale),
                    int(bw / scale), int(bh / scale),
                    conf
                ))

        # NMS
        if persons:
            rects = [[x, y, x + pw, y + ph] for x, y, pw, ph, _ in persons]
            confs = [p[4] for p in persons]
            idxs = cv2.dnn.NMSBoxes(rects, confs,
                                     self.config.PERSON_DETECTION_CONFIDENCE, 0.4)
            if len(idxs):
                persons = [persons[i] for i in idxs.flatten()]

        return persons

    def _check_restricted_zones(self, persons, frame_shape) -> bool:
        fh, fw = frame_shape[:2]
        for zone in self.config.RESTRICTED_ZONES:
            zx = int(zone['x'] / 100 * fw)
            zy = int(zone['y'] / 100 * fh)
            zw = int(zone['w'] / 100 * fw)
            zh = int(zone['h'] / 100 * fh)
            for (px, py, pw, ph, _) in persons:
                cx, cy = px + pw // 2, py + ph // 2
                if zx <= cx <= zx + zw and zy <= cy <= zy + zh:
                    return True
        return False

    def _check_loitering(self, persons, now: float) -> bool:
        GRID = 60
        current = set()
        for (x, y, pw, ph, _) in persons:
            key = f"{(x + pw//2)//GRID}_{(y + ph//2)//GRID}"
            current.add(key)
            if key not in self.loitering_tracker:
                self.loitering_tracker[key] = now
            elif now - self.loitering_tracker[key] > self.config.LOITERING_TIME_SECONDS:
                return True

        stale = [k for k in self.loitering_tracker
                 if k not in current and now - self.loitering_tracker[k] > 5]
        for k in stale:
            del self.loitering_tracker[k]

        return False

    def _check_rapid_movement(self, motion_event) -> bool:
        if not self.previous_centers or not motion_event.center_points:
            self.previous_centers = list(motion_event.center_points)
            return False

        max_d = 0.0
        for cx, cy in motion_event.center_points:
            for px, py in self.previous_centers:
                d = ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5
                max_d = max(max_d, d)

        self.previous_centers = list(motion_event.center_points)
        return max_d > 120