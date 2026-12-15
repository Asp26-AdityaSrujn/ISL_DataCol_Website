"""Generate research-grade pose outputs, normalized CSVs, quality metrics, and review media.
Raw sensor files remain untouched and authoritative."""
import argparse
import csv
import json
import shutil
import subprocess
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

BASE = Path(__file__).resolve().parent
MODELS_DIR = BASE / 'models'

POSE_CONNECTIONS = [
    (11, 12), (11, 13), (13, 15), (12, 14), (14, 16),
    (11, 23), (12, 24), (23, 24), (23, 25), (25, 27), (24, 26), (26, 28),
    (15, 17), (15, 19), (16, 18), (16, 20), (0, 11), (0, 12),
]
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20), (0, 17),
]
LANDMARK_21_NAMES = [
    'wrist',
    'thumb_cmc', 'thumb_mcp', 'thumb_ip', 'thumb_tip',
    'index_mcp', 'index_pip', 'index_dip', 'index_tip',
    'middle_mcp', 'middle_pip', 'middle_dip', 'middle_tip',
    'ring_mcp', 'ring_pip', 'ring_dip', 'ring_tip',
    'pinky_mcp', 'pinky_pip', 'pinky_dip', 'pinky_tip',
]


def probe_video(video_path: Path):
    ffprobe = shutil.which('ffprobe')
    if not ffprobe or not video_path.exists():
        return {}
    cmd = [
        ffprobe, '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'stream=width,height,codec_name,r_frame_rate,avg_frame_rate,nb_frames,bit_rate:format=duration,size',
        '-of', 'json', str(video_path),
    ]
    try:
        out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=15).decode('utf-8', errors='ignore')
        data = json.loads(out)
        st = (data.get('streams') or [{}])[0]
        fmt = data.get('format') or {}

        def parse_rate(val):
            if not val or val == '0/0':
                return None
            if '/' in str(val):
                num, den = str(val).split('/', 1)
                return round(float(num) / float(den), 2) if float(den) else None
            return round(float(val), 2)

        fps = parse_rate(st.get('avg_frame_rate')) or parse_rate(st.get('r_frame_rate'))
        dur = float(fmt['duration']) if fmt.get('duration') not in (None, 'N/A') else None
        return {
            'file': video_path.name,
            'width': st.get('width'),
            'height': st.get('height'),
            'codec': st.get('codec_name'),
            'fps': fps,
            'duration_s': round(dur, 3) if dur is not None else None,
            'size_bytes': int(fmt['size']) if fmt.get('size') else video_path.stat().st_size,
        }
    except Exception:
        return {'file': video_path.name, 'size_bytes': video_path.stat().st_size}


def extract_rgb_pose(video_path: Path, role: str, pose_dir: Path):
    pose_model = MODELS_DIR / 'pose_landmarker_full.task'
    hand_model = MODELS_DIR / 'hand_landmarker.task'
    if not pose_model.exists():
        return {'status': 'skipped', 'reason': 'pose_landmarker_full.task missing'}

    try:
        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision
    except Exception as e:
        return {'status': 'skipped', 'reason': f'MediaPipe/OpenCV unavailable: {e}'}

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return {'status': 'error', 'reason': 'Cannot open video'}

    fps_raw = cap.get(cv2.CAP_PROP_FPS)
    fps = float(fps_raw) if fps_raw and fps_raw > 1.0 and fps_raw < 300.0 else 30.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)

    pose_opts = vision.PoseLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=str(pose_model)),
        running_mode=vision.RunningMode.IMAGE,
        num_poses=1,
        min_pose_detection_confidence=0.4,
        min_tracking_confidence=0.4,
    )
    pose_landmarker = vision.PoseLandmarker.create_from_options(pose_opts)

    hand_landmarker = None
    if hand_model.exists():
        hand_opts = vision.HandLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=str(hand_model)),
            running_mode=vision.RunningMode.IMAGE,
            num_hands=2,
            min_hand_detection_confidence=0.4,
            min_tracking_confidence=0.4,
        )
        hand_landmarker = vision.HandLandmarker.create_from_options(hand_opts)

    frames_rgb = []
    timestamps_ms = []
    body_2d_list = []
    body_3d_list = []
    lh_2d_list, rh_2d_list = [], []
    lh_3d_list, rh_3d_list = [], []
    body_hits = 0
    hand_hits = 0
    frame_idx = 0
    sample_preview = None

    try:
        while True:
            ok, bgr = cap.read()
            if not ok:
                break
            if width == 0 or height == 0:
                height, width = bgr.shape[:2]
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

            ts = cap.get(cv2.CAP_PROP_POS_MSEC)
            if not ts or ts <= 0:
                ts = (frame_idx / fps) * 1000.0
            timestamps_ms.append(round(float(ts), 2))

            b2 = np.full((33, 4), np.nan, dtype=np.float32)
            b3 = np.full((33, 4), np.nan, dtype=np.float32)
            p_res = pose_landmarker.detect(mp_img)
            if p_res.pose_landmarks:
                body_hits += 1
                for j, lm in enumerate(p_res.pose_landmarks[0]):
                    b2[j] = [lm.x, lm.y, lm.z, getattr(lm, 'visibility', 1.0)]
            if p_res.pose_world_landmarks:
                for j, lm in enumerate(p_res.pose_world_landmarks[0]):
                    b3[j] = [lm.x, lm.y, lm.z, getattr(lm, 'visibility', 1.0)]

            lh2 = np.full((21, 3), np.nan, dtype=np.float32)
            rh2 = np.full((21, 3), np.nan, dtype=np.float32)
            lh3 = np.full((21, 3), np.nan, dtype=np.float32)
            rh3 = np.full((21, 3), np.nan, dtype=np.float32)

            if hand_landmarker is not None:
                h_res = hand_landmarker.detect(mp_img)
                if h_res.hand_landmarks:
                    hand_hits += 1
                    for hi, h_lms in enumerate(h_res.hand_landmarks):
                        handed = 'right'
                        if h_res.handedness and hi < len(h_res.handedness) and h_res.handedness[hi]:
                            cat = h_res.handedness[hi][0].category_name.lower()
                            handed = 'left' if 'left' in cat else 'right'
                        arr2 = lh2 if handed == 'left' else rh2
                        for j, lm in enumerate(h_lms):
                            arr2[j] = [lm.x, lm.y, lm.z]
                        if h_res.hand_world_landmarks and hi < len(h_res.hand_world_landmarks):
                            arr3 = lh3 if handed == 'left' else rh3
                            for j, lm in enumerate(h_res.hand_world_landmarks[hi]):
                                arr3[j] = [lm.x, lm.y, lm.z]

            body_2d_list.append(b2)
            body_3d_list.append(b3)
            lh_2d_list.append(lh2)
            rh_2d_list.append(rh2)
            lh_3d_list.append(lh3)
            rh_3d_list.append(rh3)

            # Keep a good mid-frame for visual skeleton overlay preview
            if p_res.pose_landmarks and (sample_preview is None or frame_idx % 15 == 0):
                sample_preview = (rgb.copy(), b2.copy(), lh2.copy(), rh2.copy(), frame_idx)
            frame_idx += 1
    finally:
        cap.release()
        pose_landmarker.close()
        if hand_landmarker is not None:
            hand_landmarker.close()

    if frame_idx == 0:
        return {'status': 'empty', 'frames': 0}

    pose_dir.mkdir(parents=True, exist_ok=True)
    body_2d = np.stack(body_2d_list, axis=0)
    body_3d = np.stack(body_3d_list, axis=0)
    lh_2d = np.stack(lh_2d_list, axis=0)
    rh_2d = np.stack(rh_2d_list, axis=0)
    lh_3d = np.stack(lh_3d_list, axis=0)
    rh_3d = np.stack(rh_3d_list, axis=0)
    ts_arr = np.array(timestamps_ms, dtype=np.float64)

    npz_path = pose_dir / f'{role}_pose.npz'
    np.savez_compressed(
        npz_path,
        body_2d=body_2d,
        body_3d_world=body_3d,
        left_hand_2d=lh_2d,
        right_hand_2d=rh_2d,
        left_hand_3d_world=lh_3d,
        right_hand_3d_world=rh_3d,
        timestamps_ms=ts_arr,
        fps=np.array([fps], dtype=np.float32),
        resolution=np.array([width, height], dtype=np.int32),
    )

    csv_path = pose_dir / f'{role}_pose_2d_3d.csv'
    with csv_path.open('w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['frame', 'timestamp_ms', 'part', 'landmark_id', 'x_2d', 'y_2d', 'z_2d', 'x_3d_m', 'y_3d_m', 'z_3d_m', 'visibility'])
        for fi in range(frame_idx):
            ts_val = timestamps_ms[fi]
            if not np.isnan(body_2d[fi, 0, 0]):
                for j in range(33):
                    w.writerow([
                        fi, ts_val, 'body', j,
                        round(float(body_2d[fi, j, 0]), 5), round(float(body_2d[fi, j, 1]), 5), round(float(body_2d[fi, j, 2]), 5),
                        round(float(body_3d[fi, j, 0]), 5), round(float(body_3d[fi, j, 1]), 5), round(float(body_3d[fi, j, 2]), 5),
                        round(float(body_2d[fi, j, 3]), 4),
                    ])
            for part_name, h2, h3 in [('left_hand', lh_2d, lh_3d), ('right_hand', rh_2d, rh_3d)]:
                if not np.isnan(h2[fi, 0, 0]):
                    for j in range(21):
                        w.writerow([
                            fi, ts_val, part_name, j,
                            round(float(h2[fi, j, 0]), 5), round(float(h2[fi, j, 1]), 5), round(float(h2[fi, j, 2]), 5),
                            round(float(h3[fi, j, 0]), 5), round(float(h3[fi, j, 1]), 5), round(float(h3[fi, j, 2]), 5),
                            1.0,
                        ])

    if sample_preview is not None:
        rgb_img, b2, lh2, rh2, fi_idx = sample_preview
        im = Image.fromarray(rgb_img)
        im.thumbnail((720, 720))
        iw, ih = im.size
        dr = ImageDraw.Draw(im)
        for a, b in POSE_CONNECTIONS:
            if not (np.isnan(b2[a, 0]) or np.isnan(b2[b, 0])):
                dr.line((b2[a, 0] * iw, b2[a, 1] * ih, b2[b, 0] * iw, b2[b, 1] * ih), fill='#38bdf8', width=3)
        for j in range(33):
            if not np.isnan(b2[j, 0]):
                x, y = b2[j, 0] * iw, b2[j, 1] * ih
                dr.ellipse((x - 3, y - 3, x + 3, y + 3), fill='#facc15')
        for hand_arr, col in [(lh2, '#2dd4bf'), (rh2, '#f472b6')]:
            if not np.isnan(hand_arr[0, 0]):
                for a, b in HAND_CONNECTIONS:
                    dr.line((hand_arr[a, 0] * iw, hand_arr[a, 1] * ih, hand_arr[b, 0] * iw, hand_arr[b, 1] * ih), fill=col, width=2)
                for j in range(21):
                    x, y = hand_arr[j, 0] * iw, hand_arr[j, 1] * ih
                    dr.ellipse((x - 2, y - 2, x + 2, y + 2), fill=col)
        dr.rectangle((6, 6, 330, 30), fill='#0b1220')
        dr.text((12, 11), f'{role.upper()} 2D+3D Pose (frame {fi_idx}/{frame_idx})', fill='#ffffff')
        im.save(pose_dir / f'{role}_pose_preview.png')

    return {
        'status': 'ok',
        'frames_processed': frame_idx,
        'body_detected_frames': body_hits,
        'body_detected_pct': round(100.0 * body_hits / frame_idx, 1),
        'hand_detected_frames': hand_hits,
        'hand_detected_pct': round(100.0 * hand_hits / frame_idx, 1),
        'npz': f'pose/{role}_pose.npz',
        'csv': f'pose/{role}_pose_2d_3d.csv',
    }


def normalize_leap_21(hands_csv: Path, out_csv: Path):
    """Build ML-ready 21-landmark 3D hand CSV from native Leap bone endpoints."""
    by_frame_hand = {}
    with hands_csv.open(encoding='utf-8') as f:
        for row in csv.DictReader(f):
            key = (row['frame_id'], row['device_us'], row['handedness'])
            bucket = by_frame_hand.setdefault(key, {})
            d = int(row['digit'])
            b = int(row['bone'])
            ep = row['endpoint']
            xyz = (row['x_mm'], row['y_mm'], row['z_mm'])
            if ep == 'wrist':
                bucket[0] = xyz
            elif d >= 0:
                base = 1 + d * 4
                if b == 0 and ep == 'next':
                    bucket[base] = xyz
                elif b == 1 and ep == 'next':
                    bucket[base + 1] = xyz
                elif b == 2 and ep == 'next':
                    bucket[base + 2] = xyz
                elif b == 3 and ep == 'next':
                    bucket[base + 3] = xyz

    written = 0
    with out_csv.open('w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['frame_id', 'device_us', 'hand', 'joint_id', 'joint_name', 'x_mm', 'y_mm', 'z_mm', 'valid'])
        for (fid, dus, hand), pts in by_frame_hand.items():
            for jid in range(21):
                if jid in pts:
                    x, y, z = pts[jid]
                    w.writerow([fid, dus, hand, jid, LANDMARK_21_NAMES[jid], x, y, z, 'true'])
                    written += 1
                else:
                    w.writerow([fid, dus, hand, jid, LANDMARK_21_NAMES[jid], '', '', '', 'false'])
    return written


def process(take: Path):
    take = Path(take)
    k = take / 'kinect'
    report = {'kinect': {}, 'leap': {}, 'rgb': {}, 'pose': {}, 'checks': []}
    ff = shutil.which('ffmpeg')

    # 1. Kinect depth / IR / body index lossless validation + previews
    for name, src, dtype in [('depth', 'depth.u16le', '<u2'), ('ir', 'ir.u16le', '<u2'), ('body_index', 'body_index.u8', 'u1')]:
        p = k / src
        if not p.exists():
            continue
        size = 512 * 424 * np.dtype(dtype).itemsize
        count, rest = divmod(p.stat().st_size, size)
        if not count or rest:
            raise ValueError(f'{p}: bad frame size')
        arr = np.memmap(p, dtype=dtype, mode='r', shape=(count, 424, 512))
        report['kinect'][name] = {'frames': count, 'shape': [424, 512], 'dtype': dtype}
        palette = np.array(
            [[45, 212, 191], [96, 165, 250], [244, 114, 182], [250, 204, 21], [167, 139, 250], [52, 211, 153], [12, 22, 36]],
            np.uint8,
        )

        def vis(f):
            if name == 'depth':
                return np.repeat(np.where(f > 0, 255 - np.clip(f.astype(np.float32) / 4500 * 255, 0, 255), 0).astype('uint8')[..., None], 3, axis=2)
            if name == 'ir':
                return np.repeat(np.clip(f.astype(np.float32) / 16000 * 255, 0, 255).astype('uint8')[..., None], 3, axis=2)
            return palette[np.where(f < 6, f, 6)]

        Image.fromarray(vis(arr[count // 2])).save(k / (name + '_preview.png'))
        if ff:
            out = k / (name + '_preview.mp4')
            cmd = [
                ff, '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
                '-s', '512x424', '-r', '30', '-i', '-', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(out),
            ]
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
            try:
                for f in arr:
                    proc.stdin.write(vis(f).tobytes())
            finally:
                proc.stdin.close()
                code = proc.wait()
            if code:
                raise RuntimeError(f'ffmpeg failed: {name}')
        del arr

    # Kinect frames & 2D/3D skeleton coverage
    k_frames = k / 'frames.csv'
    if k_frames.exists():
        with k_frames.open(encoding='utf-8') as f:
            rows = list(csv.DictReader(f))
        if rows:
            t0 = int(rows[0]['host_receive_ms'])
            t1 = int(rows[-1]['host_receive_ms'])
            dur = max(0.001, (t1 - t0) / 1000.0)
            tracked = sum(1 for r in rows if int(r.get('tracked_bodies', 0)) > 0)
            report['kinect']['summary'] = {
                'frames': len(rows),
                'duration_s': round(dur, 3),
                'measured_fps': round((len(rows) - 1) / dur, 2) if len(rows) > 1 else 0.0,
                'tracked_body_frames': tracked,
                'body_coverage_pct': round(100.0 * tracked / len(rows), 1),
            }

    # 2. Leap Motion 3D hands + normalized 21-landmark CSV + dual-view preview
    leap_frames = take / 'leap' / 'frames.csv'
    leap_hands = take / 'leap' / 'hands.csv'
    if leap_frames.exists():
        with leap_frames.open(encoding='utf-8') as f:
            lrows = list(csv.DictReader(f))
        if lrows:
            t0 = int(lrows[0]['host_receive_ms'])
            t1 = int(lrows[-1]['host_receive_ms'])
            dur = max(0.001, (t1 - t0) / 1000.0)
            with_hands = sum(1 for r in lrows if int(r.get('hand_count', 0)) > 0)
            two_hands = sum(1 for r in lrows if int(r.get('hand_count', 0)) >= 2)
            report['leap'] = {
                'frames': len(lrows),
                'duration_s': round(dur, 3),
                'measured_fps': round((len(lrows) - 1) / dur, 2) if len(lrows) > 1 else 0.0,
                'frames_with_hands': with_hands,
                'hand_coverage_pct': round(100.0 * with_hands / len(lrows), 1),
                'two_hand_pct': round(100.0 * two_hands / len(lrows), 1),
            }
    if leap_hands.exists():
        try:
            n21 = normalize_leap_21(leap_hands, leap_hands.parent / 'hands_21_landmarks.csv')
            report['leap']['normalized_21_rows'] = n21
        except Exception as e:
            report['leap']['normalized_21_error'] = str(e)

        with leap_hands.open(encoding='utf-8') as f:
            rows = csv.DictReader(f)
            first = None
            data = []
            for row in rows:
                if first is None:
                    first = row['frame_id']
                if row['frame_id'] != first:
                    break
                data.append(row)
        if data:
            im = Image.new('RGB', (760, 380), '#0c1624')
            dr = ImageDraw.Draw(im)
            dr.line((380, 0, 380, 380), fill='#1e293b', width=2)
            dr.text((15, 12), 'Leap 3D Hands — Front (X / Y mm)', fill='#e2e8f0')
            dr.text((395, 12), 'Leap 3D Hands — Top-Down (X / Z mm)', fill='#e2e8f0')
            for r in data:
                if r['endpoint'] not in ('prev', 'next', 'palm', 'wrist'):
                    continue
                col = '#2dd4bf' if r['handedness'] == 'left' else '#60a5fa'
                x_mm, y_mm, z_mm = float(r['x_mm']), float(r['y_mm']), float(r['z_mm'])
                x1, y1 = 190 + x_mm * 0.8, 355 - y_mm * 0.8
                dr.ellipse((x1 - 3, y1 - 3, x1 + 3, y1 + 3), fill=col)
                x2, z2 = 570 + x_mm * 0.8, 195 + z_mm * 0.8
                dr.ellipse((x2 - 3, z2 - 3, x2 + 3, z2 + 3), fill=col)
            im.save(leap_hands.parent / 'hands_preview.png')
            report['leap']['first_tracked_frame'] = first

    # 3. RGB FFprobe audit + 2D & 3D MediaPipe Pose extraction
    pose_dir = take / 'pose'
    for role in ('left', 'center', 'right'):
        rdir = take / role
        if not rdir.is_dir():
            continue
        vids = [p for p in rdir.glob('video.*') if p.suffix in ('.mp4', '.webm') and p.stat().st_size > 0]
        if not vids:
            continue
        vid = vids[0]
        report['rgb'][role] = probe_video(vid)
        report['pose'][role] = extract_rgb_pose(vid, role, pose_dir)

    report['note'] = (
        'Raw Kinect binary streams, native Leap CSVs, and original RGB videos are preserved losslessly. '
        '2D+3D poses are extracted via MediaPipe PoseLandmarker + HandLandmarker.'
    )
    (take / 'quality_report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    (take / 'processing_report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('take', type=Path)
    a = p.parse_args()
    print(json.dumps(process(a.take), indent=2))
