"""
Manages all camera instances.
"""
import logging
from typing import Dict, Optional, List

from camera_instance import CameraInstance
from alert_manager import AlertManager
from config import SurveillanceConfig, CameraConfig


class CameraManager:
    def __init__(self, config: SurveillanceConfig, alert_manager: AlertManager,
                 on_alert_cb=None):
        self.config        = config
        self.alert_mgr     = alert_manager
        self.on_alert_cb   = on_alert_cb
        self.cameras: Dict[str, CameraInstance] = {}
        self.logger = logging.getLogger("CameraManager")

    def init_all(self):
        """Start all cameras defined in config."""
        for cam_cfg in self.config.CAMERAS:
            if cam_cfg.enabled:
                self.add_camera(cam_cfg)
        self.logger.info(f"Initialised {len(self.cameras)} camera(s)")

    def add_camera(self, cam_cfg: CameraConfig) -> CameraInstance:
        """Add and start a camera."""
        if cam_cfg.id in self.cameras:
            self.logger.warning(f"Camera {cam_cfg.id} already exists")
            return self.cameras[cam_cfg.id]

        cam = CameraInstance(
            cam_cfg=cam_cfg,
            global_config=self.config,
            alert_manager=self.alert_mgr,
            on_alert_cb=self.on_alert_cb
        )
        cam.start()
        self.cameras[cam_cfg.id] = cam
        self.logger.info(f"Camera added: {cam_cfg.id} — {cam_cfg.name}")
        return cam

    def remove_camera(self, cam_id: str):
        cam = self.cameras.pop(cam_id, None)
        if cam:
            cam.stop()
            self.logger.info(f"Camera removed: {cam_id}")

    def stop_all(self):
        for cam in self.cameras.values():
            cam.stop()
        self.cameras.clear()

    def get(self, cam_id: str) -> Optional[CameraInstance]:
        return self.cameras.get(cam_id)

    def all(self) -> List[CameraInstance]:
        return list(self.cameras.values())

    def get_all_status(self) -> List[dict]:
        return [cam.get_status() for cam in self.cameras.values()]

    def get_alert_count(self) -> int:
        return len(self.alert_mgr.alerts)