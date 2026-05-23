import time
import logging
import threading
from datetime import datetime
from typing import List, Optional
from dataclasses import dataclass, field


@dataclass
class Alert:
    id: int
    cam_id: str
    timestamp: float
    threat_level: int
    threat_name: str
    message: str
    reasons: List[str]
    snapshot_path: Optional[str] = None
    acknowledged: bool = False


class AlertManager:
    def __init__(self, config):
        self.config  = config
        self.logger  = logging.getLogger("AlertManager")
        self.alerts: List[Alert] = []
        self._counter    = 0
        self._last_alert: dict = {}   # cam_id → last alert time
        self.callbacks   = []

    def check_and_alert(self, threat_assessment, frame=None,
                        recorder=None, cam_id: str = "") -> Optional[Alert]:
        if threat_assessment.level < 2:
            return None

        now = time.time()
        last = self._last_alert.get(cam_id, 0)
        if now - last < self.config.ALERT_COOLDOWN_SECONDS:
            return None

        self._counter += 1
        self._last_alert[cam_id] = now

        snap = None
        if frame is not None and recorder:
            snap = recorder.save_snapshot(frame, f"alert_lv{threat_assessment.level}")

        msg = (f"ALERT [{cam_id}] {threat_assessment.level_name} — "
               f"{', '.join(threat_assessment.reasons)}")

        alert = Alert(
            id=self._counter,
            cam_id=cam_id,
            timestamp=now,
            threat_level=threat_assessment.level,
            threat_name=threat_assessment.level_name,
            message=msg,
            reasons=threat_assessment.reasons,
            snapshot_path=snap,
        )

        self.alerts.append(alert)
        if len(self.alerts) > 500:
            self.alerts = self.alerts[-250:]

        self.logger.warning(f"Alert #{alert.id} cam={cam_id}: {alert.threat_name}")

        for cb in self.callbacks:
            try:
                cb(alert)
            except Exception as e:
                self.logger.error(f"Alert callback error: {e}")

        return alert

    def get_alerts(self, limit=50, cam_id: str = "") -> List[dict]:
        alerts = self.alerts
        if cam_id:
            alerts = [a for a in alerts if a.cam_id == cam_id]
        return [
            {
                'id':           a.id,
                'cam_id':       a.cam_id,
                'timestamp':    a.timestamp,
                'time_str':     datetime.fromtimestamp(a.timestamp).isoformat(),
                'threat_level': a.threat_level,
                'threat_name':  a.threat_name,
                'message':      a.message,
                'reasons':      a.reasons,
                'acknowledged': a.acknowledged,
            }
            for a in reversed(alerts[-limit:])
        ]

    def acknowledge_alert(self, alert_id: int) -> bool:
        for a in self.alerts:
            if a.id == alert_id:
                a.acknowledged = True
                return True
        return False

    def on_alert(self, callback):
        self.callbacks.append(callback)