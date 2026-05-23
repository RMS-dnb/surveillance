import cv2
import os
import time
import logging
import threading
import numpy as np
from flask import Flask, Response, render_template, jsonify, request, send_file
from flask_socketio import SocketIO
from datetime import datetime

from config import config, CameraConfig
from camera_manager import CameraManager
from alert_manager import AlertManager

# ── Paths ──
BASE_DIR     = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(BASE_DIR, 'frontend')
if not os.path.isdir(FRONTEND_DIR) and os.path.isdir('frontend'):
    FRONTEND_DIR = os.path.abspath('frontend')

# ── Logging ──
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(name)s] %(levelname)s: %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(f'{config.LOGS_DIR}/surveillance.log')
    ]
)
logger = logging.getLogger("App")

# ── Flask ──
app = Flask(
    __name__,
    template_folder=FRONTEND_DIR,
    static_folder=FRONTEND_DIR,
    static_url_path=''
)
app.config['SECRET_KEY'] = config.SECRET_KEY
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

# ── Alert manager & Camera manager ──
alert_mgr = AlertManager(config)


def on_alert(cam_id: str, alert):
    """Called from camera threads — emit via socketio."""
    socketio.emit('alert', {
        'id':       alert.id,
        'cam_id':   cam_id,
        'level':    alert.threat_level,
        'name':     alert.threat_name,
        'reasons':  alert.reasons,
        'time':     datetime.now().isoformat(),
    })


cam_mgr = CameraManager(config, alert_mgr, on_alert_cb=on_alert)


# ═══════════════════════════════════
# MJPEG STREAMS — one per camera
# ═══════════════════════════════════

def stream_generator(cam_id: str):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return

    while cam.is_running:
        jpeg = cam.get_frame_jpeg(quality=75)
        yield (
            b'--frame\r\n'
            b'Content-Type: image/jpeg\r\n\r\n'
            + jpeg + b'\r\n'
        )
        time.sleep(1 / 30)


# ═══════════════════════════════════
# ROUTES
# ═══════════════════════════════════

@app.route('/')
def index():
    return render_template('index.html')


# ── Per-camera video stream ──
@app.route('/video/<cam_id>')
def video_feed(cam_id):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return "Camera not found", 404
    return Response(
        stream_generator(cam_id),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )


# ── All cameras status ──
@app.route('/api/cameras')
def get_cameras():
    return jsonify(cam_mgr.get_all_status())


# ── Single camera status ──
@app.route('/api/cameras/<cam_id>/status')
def get_camera_status(cam_id):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(cam.get_status())


# ── Add camera ──
@app.route('/api/cameras', methods=['POST'])
def add_camera():
    data   = request.json or {}
    cam_id = data.get('id') or f"cam_{len(cam_mgr.cameras)}"

    if cam_mgr.get(cam_id):
        return jsonify({'error': 'ID already exists'}), 400

    cam_cfg = CameraConfig(
        id       = cam_id,
        index    = int(data.get('index', 0)),
        source   = data.get('source', ''),
        name     = data.get('name', f'Camera {cam_id}'),
        location = data.get('location', ''),
        width    = int(data.get('width', 1280)),
        height   = int(data.get('height', 720)),
        fps      = int(data.get('fps', 30)),
    )

    config.CAMERAS.append(cam_cfg)
    cam = cam_mgr.add_camera(cam_cfg)

    return jsonify({'status': 'added', 'cam_id': cam_id})


# ── Remove camera ──
@app.route('/api/cameras/<cam_id>', methods=['DELETE'])
def remove_camera(cam_id):
    cam_mgr.remove_camera(cam_id)
    config.CAMERAS = [c for c in config.CAMERAS if c.id != cam_id]
    return jsonify({'status': 'removed'})


# ── Arm / Disarm ──
@app.route('/api/cameras/<cam_id>/arm', methods=['POST'])
def arm_camera(cam_id):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return jsonify({'error': 'Not found'}), 404
    cam.is_armed = True
    socketio.emit('camera_state', {'cam_id': cam_id, 'armed': True})
    return jsonify({'status': 'armed'})


@app.route('/api/cameras/<cam_id>/disarm', methods=['POST'])
def disarm_camera(cam_id):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return jsonify({'error': 'Not found'}), 404
    cam.is_armed = False
    if cam.recorder.is_recording:
        cam.recorder.stop_recording()
    socketio.emit('camera_state', {'cam_id': cam_id, 'armed': False})
    return jsonify({'status': 'disarmed'})


# ── Arm / Disarm ALL ──
@app.route('/api/arm_all', methods=['POST'])
def arm_all():
    for cam in cam_mgr.all():
        cam.is_armed = True
    socketio.emit('all_armed', {'armed': True})
    return jsonify({'status': 'all_armed'})


@app.route('/api/disarm_all', methods=['POST'])
def disarm_all():
    for cam in cam_mgr.all():
        cam.is_armed = False
        if cam.recorder.is_recording:
            cam.recorder.stop_recording()
    socketio.emit('all_armed', {'armed': False})
    return jsonify({'status': 'all_disarmed'})


# ── Recording ──
@app.route('/api/cameras/<cam_id>/record/start', methods=['POST'])
def start_rec(cam_id):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return jsonify({'error': 'Not found'}), 404
    cam.manual_recording = True
    cam.recorder.start_recording(trigger="manual")
    return jsonify({'status': 'recording_started'})


@app.route('/api/cameras/<cam_id>/record/stop', methods=['POST'])
def stop_rec(cam_id):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return jsonify({'error': 'Not found'}), 404
    cam.manual_recording = False
    info = cam.recorder.stop_recording()
    return jsonify({
        'status':   'stopped',
        'filename': info.filename if info else None,
        'size_mb':  info.file_size_mb if info else 0,
    })


# ── Snapshot ──
@app.route('/api/cameras/<cam_id>/snapshot', methods=['POST'])
def snapshot(cam_id):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return jsonify({'error': 'Not found'}), 404
    with cam.frame_lock:
        frame = cam.latest_frame
    if frame is None:
        return jsonify({'error': 'No frame'}), 500
    path = cam.recorder.save_snapshot(frame, "manual")
    return jsonify({'status': 'ok', 'path': path})


# ── Recordings list ──
@app.route('/api/recordings')
def list_recordings():
    cam_id = request.args.get('cam_id', '')
    cams = cam_mgr.all()
    if not cams:
        return jsonify([])
    return jsonify(cams[0].recorder.get_recordings(cam_id_filter=cam_id))


@app.route('/api/recordings/<filename>')
def get_recording(filename):
    filepath = os.path.join(config.RECORDINGS_DIR, filename)
    if os.path.exists(filepath):
        if filename.endswith('.avi'):
            return send_file(filepath, mimetype='video/x-msvideo')
        return send_file(filepath, mimetype='video/mp4')
    return jsonify({'error': 'Not found'}), 404


@app.route('/api/recordings/<filename>', methods=['DELETE'])
def delete_recording(filename):
    filepath = os.path.join(config.RECORDINGS_DIR, filename)
    if os.path.exists(filepath):
        os.remove(filepath)
        return jsonify({'status': 'deleted'})
    return jsonify({'error': 'Not found'}), 404


# ── Alerts ──
@app.route('/api/alerts')
def get_alerts():
    cam_id = request.args.get('cam_id', '')
    limit  = request.args.get('limit', 50, type=int)
    return jsonify(alert_mgr.get_alerts(limit=limit, cam_id=cam_id))


@app.route('/api/alerts/<int:alert_id>/acknowledge', methods=['POST'])
def ack_alert(alert_id):
    if alert_mgr.acknowledge_alert(alert_id):
        return jsonify({'status': 'ok'})
    return jsonify({'error': 'Not found'}), 404


# ── Night vision ──
@app.route('/api/cameras/<cam_id>/nightvision/enable', methods=['POST'])
def nv_enable(cam_id):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return jsonify({'error': 'Not found'}), 404
    cam.nv_enabled = True
    socketio.emit('camera_state', {'cam_id': cam_id, 'nv_enabled': True})
    return jsonify({'status': 'nv_enabled'})


@app.route('/api/cameras/<cam_id>/nightvision/disable', methods=['POST'])
def nv_disable(cam_id):
    cam = cam_mgr.get(cam_id)
    if not cam:
        return jsonify({'error': 'Not found'}), 404
    cam.nv_enabled = False
    socketio.emit('camera_state', {'cam_id': cam_id, 'nv_enabled': False})
    return jsonify({'status': 'nv_disabled'})


# ── Zones ──
@app.route('/api/cameras/<cam_id>/zones', methods=['GET'])
def get_zones(cam_id):
    return jsonify(config.get_zones(cam_id))


@app.route('/api/cameras/<cam_id>/zones', methods=['POST'])
def set_zones(cam_id):
    zones = request.json.get('zones', [])
    config.set_zones(cam_id, zones)
    return jsonify({'status': 'updated'})


# ── Config ──
@app.route('/api/config', methods=['GET'])
def get_config():
    return jsonify({
        'min_contour_area':             config.MIN_CONTOUR_AREA,
        'person_detection_confidence':  config.PERSON_DETECTION_CONFIDENCE,
        'restricted_hours_start':       config.RESTRICTED_HOURS_START,
        'restricted_hours_end':         config.RESTRICTED_HOURS_END,
        'loitering_time':               config.LOITERING_TIME_SECONDS,
        'alert_cooldown':               config.ALERT_COOLDOWN_SECONDS,
        'post_record_seconds':          config.POST_RECORD_SECONDS,
    })


@app.route('/api/config', methods=['PUT'])
def update_config():
    data = request.json or {}
    m = {
        'min_contour_area':            ('MIN_CONTOUR_AREA', int),
        'person_detection_confidence': ('PERSON_DETECTION_CONFIDENCE', float),
        'restricted_hours_start':      ('RESTRICTED_HOURS_START', int),
        'restricted_hours_end':        ('RESTRICTED_HOURS_END', int),
        'loitering_time':              ('LOITERING_TIME_SECONDS', int),
        'alert_cooldown':              ('ALERT_COOLDOWN_SECONDS', int),
        'post_record_seconds':         ('POST_RECORD_SECONDS', int),
    }
    for k, (attr, cast) in m.items():
        if k in data:
            setattr(config, attr, cast(data[k]))
    return jsonify({'status': 'updated'})


@app.route('/debug/paths')
def debug_paths():
    files = []
    for root, _, fs in os.walk(FRONTEND_DIR):
        for f in fs:
            files.append(os.path.relpath(
                os.path.join(root, f), FRONTEND_DIR).replace('\\', '/'))
    return jsonify({
        'frontend_dir': FRONTEND_DIR,
        'exists': os.path.isdir(FRONTEND_DIR),
        'files': sorted(files),
    })


# ── WebSocket ──
@socketio.on('connect')
def on_connect():
    logger.info("Client connected")
    socketio.emit('cameras_init', cam_mgr.get_all_status())


@socketio.on('disconnect')
def on_disconnect():
    logger.info("Client disconnected")


# ── Main ──
if __name__ == '__main__':
    try:
        cam_mgr.init_all()
        logger.info(f"Running on http://{config.HOST}:{config.PORT}")
        socketio.run(
            app,
            host=config.HOST,
            port=config.PORT,
            debug=False,
            allow_unsafe_werkzeug=True
        )
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    finally:
        cam_mgr.stop_all()