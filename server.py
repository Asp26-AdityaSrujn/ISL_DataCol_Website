import contextlib, csv, io, socket
import os, time, json, uuid, hashlib, threading, shutil, subprocess, secrets, re, sqlite3
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('ISL_DATA', str(BASE / 'data'))).resolve()
ROOT.mkdir(parents=True, exist_ok=True)
CONTROL = ROOT / 'control'
CONTROL.mkdir(exist_ok=True)
TAKES = ROOT / 'takes'
TAKES.mkdir(exist_ok=True)

TOKEN = os.environ.get('ISL_TOKEN', '')
SCHEME = os.environ.get('ISL_SCHEME', 'https' if (BASE / 'lan.pem').exists() else 'http')
PORT = int(os.environ.get('ISL_PORT', '8000'))
ROLES = ('left', 'center', 'right', 'kinect', 'leap')
PHONES = ROLES[:3]
CONDITIONS = (
    'normal', 'low_light', 'backlight', 'clutter',
    'fast_signing', 'standing', 'seated', 'partial_occlusion', 'other'
)

DEFAULT_GLOSSES = [
    {'id': 'G0001', 'label': 'HELLO', 'mode': 'isolated', 'category': 'Greetings'},
    {'id': 'G0002', 'label': 'WATER', 'mode': 'isolated', 'category': 'Everyday'},
    {'id': 'G0003', 'label': 'THANK YOU', 'mode': 'isolated', 'category': 'Greetings'},
    {'id': 'G0004', 'label': 'HELP', 'mode': 'isolated', 'category': 'Emergency'},
    {'id': 'G0005', 'label': 'EAT', 'mode': 'isolated', 'category': 'Everyday'},
    {'id': 'G0006', 'label': 'BOOK', 'mode': 'isolated', 'category': 'Education'},
    {'id': 'G0007', 'label': 'GOOD', 'mode': 'isolated', 'category': 'Emotions'},
    {'id': 'G0008', 'label': 'COME', 'mode': 'isolated', 'category': 'Actions'},
    {'id': 'G0009', 'label': 'GO', 'mode': 'isolated', 'category': 'Actions'},
    {'id': 'G0010', 'label': 'STOP', 'mode': 'isolated', 'category': 'Actions'},
    {'id': 'S0001', 'label': 'I WANT WATER', 'mode': 'continuous', 'category': 'Sentence'},
    {'id': 'S0002', 'label': 'HELLO HOW ARE YOU', 'mode': 'continuous', 'category': 'Sentence'},
    {'id': 'S0003', 'label': 'PLEASE HELP ME', 'mode': 'continuous', 'category': 'Sentence'},
    {'id': 'S0004', 'label': 'THANK YOU VERY MUCH', 'mode': 'continuous', 'category': 'Sentence'},
    {'id': 'S0005', 'label': 'WHERE IS THE BOOK', 'mode': 'continuous', 'category': 'Sentence'},
]

LOCK = threading.RLock()
APP = FastAPI(title='ISL-Multi360 Studio API')
devices = {}
active = None
previews = {}
processing = set()
signer_prompt = {
    'participant': 'P001',
    'gloss': 'G0001 - HELLO',
    'repetition': 1,
    'mode': 'isolated',
    'condition': 'normal',
    'posture': 'standing',
    'message': 'Stand comfortably inside the frame',
    'updated_ms': 0,
}


def now():
    return time.time_ns() // 1_000_000


def atomic(p, data):
    p = Path(p)
    tmp = p.with_name(p.name + '.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(data, encoding='utf-8', newline='\n')
    os.replace(tmp, p)


def manifest(t):
    return json.loads((TAKES / t / 'manifest.json').read_text(encoding='utf-8'))


def save(m):
    atomic(TAKES / m['id'] / 'manifest.json', json.dumps(m, indent=2))
    with contextlib.closing(sqlite3.connect(ROOT / 'index.sqlite3')) as db, db:
        db.execute(
            'CREATE TABLE IF NOT EXISTS takes '
            '(id TEXT PRIMARY KEY, status TEXT, participant TEXT, gloss TEXT, condition TEXT, created_ms INTEGER)'
        )
        db.execute(
            'INSERT OR REPLACE INTO takes VALUES (?,?,?,?,?,?)',
            (m['id'], m['status'], m['participant'], m['gloss'], m['condition'], m['created_ms']),
        )


def filehash(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def safeid(t):
    if not re.fullmatch('[a-f0-9]{32}', t) or not (TAKES / t / 'manifest.json').exists():
        raise HTTPException(404, 'Unknown take')
    return t


def live(r):
    if r in PHONES:
        return now() - devices.get(r, {}).get('seen', 0) < 3500 and devices.get(r, {}).get('ready', False)
    p = CONTROL / (r + '.heartbeat')
    try:
        return p.exists() and time.time() - p.stat().st_mtime < 4
    except OSError:
        return False


def command(r, action, t='', when=0):
    atomic(CONTROL / (r + '.command'), f'{action}\n{t}\n{when}\n')


def load_glosses():
    gp = ROOT / 'glosses.json'
    if not gp.exists():
        atomic(gp, json.dumps(DEFAULT_GLOSSES, indent=2))
        return list(DEFAULT_GLOSSES)
    try:
        return json.loads(gp.read_text(encoding='utf-8'))
    except (ValueError, OSError):
        return list(DEFAULT_GLOSSES)


def detect_lan_ips():
    found = []
    if os.name == 'nt':
        try:
            ps = (
                "Get-NetIPAddress -AddressFamily IPv4 | "
                "Where-Object {$_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*'} | "
                "Select-Object InterfaceAlias,IPAddress | ConvertTo-Json -Compress"
            )
            out = subprocess.check_output(
                ['powershell', '-NoProfile', '-Command', ps],
                stderr=subprocess.DEVNULL,
                timeout=4,
            ).decode('utf-8', errors='ignore').strip()
            if out:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                for item in parsed:
                    iface = str(item.get('InterfaceAlias', 'LAN'))
                    ip = str(item.get('IPAddress', ''))
                    if ip:
                        found.append({'iface': iface, 'ip': ip, 'preferred': 'wi-fi' in iface.lower() or 'wifi' in iface.lower()})
        except Exception:
            pass
    if not found:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(('8.8.8.8', 80))
            ip = s.getsockname()[0]
            s.close()
            found.append({'iface': 'Default', 'ip': ip, 'preferred': True})
        except Exception:
            found.append({'iface': 'Localhost', 'ip': '127.0.0.1', 'preferred': True})
    found.sort(key=lambda x: (not x['preferred'], x['iface']))
    if found and not any(x['preferred'] for x in found):
        found[0]['preferred'] = True
    return found


def status(m):
    if m['status'] not in ('recording', 'finalizing'):
        return m
    if m['status'] == 'finalizing':
        files = {}
        for r in m['roles']:
            d = TAKES / m['id'] / r
            marker = d / 'done.json'
            if marker.exists():
                try:
                    files[r] = json.loads(marker.read_text(encoding='utf-8'))
                except (ValueError, OSError):
                    pass
        previous = m.get('results', {})
        m['results'] = files
        if len(files) == len(m['roles']):
            m['status'] = 'review' if all(v.get('ok') for v in files.values()) else 'incomplete'
        elif now() - m['stop_ms'] > 180000:
            m['status'] = 'incomplete'
        if files != previous or m['status'] != 'finalizing':
            save(m)
        if m['status'] in ('review', 'incomplete'):
            queue_process(m['id'])
    return m


def queue_process(t):
    if t in processing:
        return
    processing.add(t)

    def job():
        try:
            from process_take import process
            process(TAKES / t)
        except Exception as e:
            atomic(TAKES / t / 'processing_error.txt', str(e))
        finally:
            with LOCK:
                processing.discard(t)

    threading.Thread(target=job, daemon=True).start()


@APP.middleware('http')
async def auth(req, call):
    # Static UI pages & public CA cert contain no participant data.
    if TOKEN and req.url.path.startswith(('/api/', '/media/')):
        tok = req.headers.get('x-token', req.query_params.get('token', ''))
        if not secrets.compare_digest(tok, TOKEN):
            return JSONResponse({'detail': 'Invalid session token'}, 401)
    return await call(req)


@APP.on_event('startup')
def recovery():
    global active
    for r in ROLES:
        command(r, 'idle')
    for p in TAKES.glob('*/manifest.json'):
        try:
            m = json.loads(p.read_text(encoding='utf-8'))
            if m['status'] in ('recording', 'finalizing'):
                m['status'] = 'incomplete'
                m['recovery'] = 'Server restarted'
                save(m)
        except (ValueError, OSError):
            pass


@APP.get('/')
def dash():
    return FileResponse(BASE / 'web/dashboard.html')


@APP.get('/phone')
def phone():
    return FileResponse(BASE / 'web/phone.html')


@APP.get('/signer')
def signer():
    return FileResponse(BASE / 'web/signer.html')


@APP.get('/ca/rootCA.pem')
def download_ca():
    ca = BASE / 'certs/rootCA.pem'
    if not ca.exists():
        raise HTTPException(404, 'Root CA not generated yet')
    return FileResponse(ca, media_type='application/x-x509-ca-cert', filename='ISL-Multi360-rootCA.pem')


@APP.get('/api/clock')
def clock():
    return {'ms': now()}


@APP.get('/api/network')
def network(req: Request):
    ips = detect_lan_ips()
    free_gb = round(shutil.disk_usage(ROOT).free / (1024 ** 3), 2)
    return {
        'ips': ips,
        'scheme': req.url.scheme or SCHEME,
        'port': req.url.port or PORT,
        'ca_available': (BASE / 'certs/rootCA.pem').exists(),
        'data_root': str(ROOT),
        'free_gb': free_gb,
    }


@APP.get('/api/qr.svg')
def qr_svg(data: str = Query(..., min_length=1, max_length=2000)):
    try:
        import qrcode
    except ImportError:
        raise HTTPException(503, 'qrcode package not installed')
    qr = qrcode.QRCode(border=2, box_size=1)
    qr.add_data(data)
    qr.make(fit=True)
    mat = qr.get_matrix()
    n = len(mat)
    rects = []
    for y, row in enumerate(mat):
        for x, cell in enumerate(row):
            if cell:
                rects.append(f'<rect x="{x}" y="{y}" width="1" height="1"/>')
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges">'
        f'<rect width="{n}" height="{n}" fill="#ffffff"/>'
        f'<g fill="#0b1220">{"".join(rects)}</g></svg>'
    )
    return Response(svg, media_type='image/svg+xml', headers={'Cache-Control': 'no-store'})


@APP.get('/api/glosses')
def get_glosses():
    return {'items': load_glosses()}


@APP.post('/api/glosses')
def save_glosses(body: dict):
    items = body.get('items')
    if not isinstance(items, list):
        raise HTTPException(400, 'items list required')
    cleaned = []
    for i, item in enumerate(items, 1):
        if isinstance(item, str):
            lbl = item.strip()
            if not lbl:
                continue
            cleaned.append({'id': f'G{i:04d}', 'label': lbl, 'mode': 'isolated', 'category': 'Custom'})
        elif isinstance(item, dict) and str(item.get('label', '')).strip():
            cleaned.append({
                'id': str(item.get('id') or f'G{i:04d}').strip(),
                'label': str(item.get('label')).strip(),
                'mode': 'continuous' if item.get('mode') == 'continuous' else 'isolated',
                'category': str(item.get('category') or 'Custom').strip(),
            })
    if not cleaned:
        raise HTTPException(400, 'No valid glosses provided')
    atomic(ROOT / 'glosses.json', json.dumps(cleaned, indent=2))
    return {'count': len(cleaned), 'items': cleaned}


@APP.get('/api/signer')
def get_signer():
    with LOCK:
        m = status(manifest(active)) if active else None
        return {
            'prompt': signer_prompt,
            'active': m if (m and m['status'] in ('recording', 'finalizing')) else None,
            'server_ms': now(),
        }


@APP.post('/api/signer/prompt')
def set_signer_prompt(body: dict):
    with LOCK:
        for k in ('participant', 'gloss', 'repetition', 'mode', 'condition', 'posture', 'message'):
            if k in body:
                signer_prompt[k] = body[k]
        signer_prompt['updated_ms'] = now()
        return signer_prompt


@APP.post('/api/phone/{r}/heartbeat')
def heartbeat(r: str, info: dict):
    if r not in PHONES:
        raise HTTPException(400, 'Phone role required')
    with LOCK:
        old = devices.get(r, {})
        if now() - old.get('seen', 0) < 3500 and old.get('client') != info.get('client'):
            raise HTTPException(409, 'Role occupied by another phone')
        devices[r] = {**info, 'seen': now()}
        p = CONTROL / (r + '.command')
        return {'command': p.read_text(encoding='utf-8').splitlines() if p.exists() else ['idle', '', '0']}


@APP.put('/api/phone/{r}/preview')
async def preview(r: str, req: Request):
    if r not in PHONES:
        raise HTTPException(400)
    b = await req.body()
    if len(b) > 400000:
        raise HTTPException(413)
    previews[r] = b
    return {'ok': True}


@APP.get('/api/preview/{r}')
def getpreview(r: str):
    if r in ('depth', 'ir', 'body_index', 'leap'):
        if not live('leap' if r == 'leap' else 'kinect'):
            raise HTTPException(404)
        from PIL import Image, ImageDraw
        import numpy as np
        p = CONTROL / (r + '.preview')
        if not p.exists():
            raise HTTPException(404)
        try:
            if r == 'leap':
                im = Image.new('RGB', (512, 424), '#0c1624')
                dr = ImageDraw.Draw(im)
                # Grid lines
                for gx in range(64, 512, 64):
                    dr.line((gx, 0, gx, 424), fill='#16263b', width=1)
                for gy in range(64, 424, 64):
                    dr.line((0, gy, 512, gy), fill='#16263b', width=1)
                dr.text((12, 10), 'Leap 3D Hands (Front X-Y)', fill='#94a3b8')
                lines = [ln for ln in p.read_text(encoding='utf-8').splitlines() if ln.strip()]
                if not lines:
                    dr.text((160, 200), 'Place hands above Leap sensor', fill='#64748b')
                for line in lines:
                    h, x, y, X, Y = map(float, line.split(','))
                    col = '#2dd4bf' if h == 0 else '#60a5fa'
                    dr.line((256 + x, 410 - y, 256 + X, 410 - Y), fill=col, width=3)
            else:
                a = np.frombuffer(p.read_bytes(), dtype='u1' if r == 'body_index' else '<u2').reshape(424, 512)
                if r == 'body_index':
                    colors = np.array(
                        [[45, 212, 191], [96, 165, 250], [244, 114, 182], [250, 204, 21], [167, 139, 250], [52, 211, 153], [12, 22, 36]],
                        np.uint8,
                    )
                    im = Image.fromarray(colors[np.where(a < 6, a, 6)])
                else:
                    im = Image.fromarray(
                        (
                            np.where(a > 0, 255 - np.clip(a.astype(float) / 4500 * 255, 0, 255), 0)
                            if r == 'depth'
                            else np.clip(a.astype(float) / 16000 * 255, 0, 255)
                        ).astype('uint8')
                    )
        except (OSError, ValueError):
            raise HTTPException(404)
        buf = io.BytesIO()
        im.convert('RGB').save(buf, format='JPEG', quality=78)
        return Response(buf.getvalue(), media_type='image/jpeg', headers={'Cache-Control': 'no-store'})
    if r not in previews or not live(r):
        raise HTTPException(404)
    return Response(previews[r], media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@APP.get('/api/state')
def state():
    global active
    with LOCK:
        m = status(manifest(active)) if active else None
        if m and m['status'] not in ('recording', 'finalizing'):
            active = None
        return {
            'devices': {
                r: {
                    'ready': live(r),
                    **({'settings': devices.get(r, {})} if r in PHONES else {}),
                }
                for r in ROLES
            },
            'active': m if active else None,
            'conditions': CONDITIONS,
            'processing': list(processing),
            'server_ms': now(),
        }


@APP.get('/api/stats')
def stats():
    with LOCK:
        rows = [status(json.loads(p.read_text(encoding='utf-8'))) for p in TAKES.glob('*/manifest.json')]
        approved = sum(1 for m in rows if m['status'] == 'approved_pilot')
        test_saved = sum(1 for m in rows if m['status'] == 'test_saved')
        full_5 = sum(1 for m in rows if m.get('capture_tier') == 'full_multimodal' or len(m.get('roles', [])) == 5)
        partial = sum(1 for m in rows if m.get('capture_tier') in ('partial_test', 'partial_pilot') or len(m.get('roles', [])) < 5)
        participants = len({m.get('participant', '') for m in rows if m.get('participant')})
        glosses = len({m.get('gloss', '') for m in rows if m.get('gloss')})
        free_gb = round(shutil.disk_usage(ROOT).free / (1024 ** 3), 2)
        return {
            'total_takes': len(rows),
            'approved': approved,
            'test_saved': test_saved,
            'full_multimodal': full_5,
            'partial': partial,
            'participants': participants,
            'glosses': glosses,
            'free_gb': free_gb,
            'processing_count': len(processing),
        }


class Start(BaseModel):
    participant: str = Field(min_length=1, max_length=80)
    gloss: str = Field(min_length=1, max_length=200)
    repetition: int = Field(ge=1, le=100)
    condition: str = 'normal'
    mode: str = 'isolated'
    notes: str = ''
    height_cm: float | None = None
    posture: str = 'standing'
    roles: list[str] = list(ROLES)
    consent: bool = False
    placement: bool = False
    calibration_id: str = 'uncalibrated'
    lux: float | None = None
    test_mode: bool = False
    lead_in_ms: int = Field(default=2500, ge=500, le=10000)


@APP.post('/api/start')
def start(s: Start):
    global active
    with LOCK:
        if active:
            m = status(manifest(active))
            if m['status'] in ('recording', 'finalizing'):
                raise HTTPException(409, 'Previous take still active')

        if s.condition not in CONDITIONS or s.mode not in ('isolated', 'continuous'):
            raise HTTPException(400, 'Invalid configuration')
        if any(r not in ROLES for r in s.roles) or len(set(s.roles)) != len(s.roles):
            raise HTTPException(400, 'Invalid device roles')

        selected_roles = list(s.roles)
        if s.test_mode:
            # In Test / Partial mode, automatically keep whichever selected devices are online
            # (or all online devices if none explicitly selected), so testing never blocks on missing hardware.
            online_all = [r for r in ROLES if live(r)]
            selected_roles = [r for r in selected_roles if live(r)] if selected_roles else online_all
            if not selected_roles:
                raise HTTPException(409, 'No devices online to record. Connect at least 1 phone, Kinect, or Leap Motion.')
        else:
            if not s.consent or not s.placement:
                raise HTTPException(400, 'Consent and placement checks required')
            if not selected_roles:
                raise HTTPException(400, 'Select at least one device role')
            offline = [r for r in selected_roles if not live(r)]
            if offline:
                raise HTTPException(409, 'Offline: ' + ', '.join(offline))

        if shutil.disk_usage(ROOT).free < 2 * 1024 ** 3:
            raise HTTPException(507, 'Less than 2 GiB free')

        t = uuid.uuid4().hex
        (TAKES / t).mkdir()
        for r in selected_roles:
            (TAKES / t / r).mkdir()

        capture_tier = (
            'partial_test'
            if s.test_mode
            else ('full_multimodal' if set(selected_roles) == set(ROLES) else 'partial_pilot')
        )
        m = {
            **s.model_dump(),
            'roles': selected_roles,
            'capture_tier': capture_tier,
            'id': t,
            'created_ms': now(),
            'start_ms': now() + s.lead_in_ms,
            'status': 'recording',
            'results': {},
            'sync_verified': False,
            'pilot_only': True,
        }
        save(m)
        active = t
        signer_prompt.update({
            'participant': s.participant,
            'gloss': s.gloss,
            'repetition': s.repetition,
            'mode': s.mode,
            'condition': s.condition,
            'posture': s.posture,
            'updated_ms': now(),
        })
        for r in selected_roles:
            command(r, 'start', t, m['start_ms'])
        return m


@APP.post('/api/stop')
def stop():
    with LOCK:
        if not active:
            raise HTTPException(409, 'No active take')
        m = manifest(active)
        if m['status'] != 'recording':
            raise HTTPException(409, 'Not recording')
        m['stop_ms'] = max(now() + 600, m['start_ms'] + 500)
        m['status'] = 'finalizing'
        save(m)
        for r in m['roles']:
            command(r, 'stop', active, m['stop_ms'])
        return m


@APP.put('/api/upload/{t}/{r}/{name}')
async def upload(t: str, r: str, name: str, req: Request):
    safeid(t)
    if r not in PHONES or name not in ('video.webm', 'video.mp4', 'timing.json'):
        raise HTTPException(400, 'Invalid file')
    d = TAKES / t / r
    if not d.is_dir() or manifest(t)['status'] not in ('recording', 'finalizing', 'incomplete'):
        raise HTTPException(409, 'Take not accepting files')
    dest = d / name
    tmp = d / (name + '.' + uuid.uuid4().hex + '.part')
    h = hashlib.sha256()
    n = 0
    try:
        with tmp.open('wb') as f:
            async for chunk in req.stream():
                n += len(chunk)
                if n > 1024 ** 3:
                    raise HTTPException(413, 'File too large')
                f.write(chunk)
                h.update(chunk)
        if not n:
            raise HTTPException(400, 'Empty upload')
        with LOCK:
            if dest.exists():
                if filehash(dest) != h.hexdigest():
                    raise HTTPException(409, 'Different file already exists')
            else:
                os.replace(tmp, dest)
        return {'bytes': n, 'sha256': h.hexdigest()}
    finally:
        tmp.unlink(missing_ok=True)


@APP.post('/api/upload/{t}/{r}/finish')
def finish(t: str, r: str, info: dict):
    safeid(t)
    d = TAKES / t / r
    if r not in PHONES or not d.is_dir():
        raise HTTPException(400)
    with LOCK:
        if manifest(t)['status'] not in ('recording', 'finalizing', 'incomplete'):
            raise HTTPException(409, 'Take closed')
        videos = [p for p in d.glob('video.*') if p.suffix in ('.mp4', '.webm') and p.stat().st_size > 0]
        ok = bool(videos and (d / 'timing.json').exists() and info.get('ok'))
        result = {
            'ok': ok,
            'detail': info.get('detail', ''),
            'files': [{'name': p.name, 'bytes': p.stat().st_size, 'sha256': filehash(p)} for p in videos]
            + (
                [{'name': 'timing.json', 'bytes': (d / 'timing.json').stat().st_size, 'sha256': filehash(d / 'timing.json')}]
                if (d / 'timing.json').exists()
                else []
            ),
        }
        atomic(d / 'done.json', json.dumps(result))
        return result


@APP.get('/api/takes')
def takes():
    with LOCK:
        rows = [status(json.loads(p.read_text(encoding='utf-8'))) for p in TAKES.glob('*/manifest.json')]
        return sorted(rows, key=lambda m: m['created_ms'], reverse=True)


@APP.get('/api/takes/{t}')
def gettake(t: str):
    safeid(t)
    m = status(manifest(t))
    m['files'] = sorted(
        str(p.relative_to(TAKES / t)).replace('\\', '/')
        for p in (TAKES / t).rglob('*')
        if p.is_file() and not p.name.endswith(('.part', '.tmp'))
    )
    qr = TAKES / t / 'quality_report.json'
    if qr.exists():
        try:
            m['quality_report'] = json.loads(qr.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            pass
    pr = TAKES / t / 'processing_report.json'
    if pr.exists():
        try:
            m['processing_report'] = json.loads(pr.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            pass
    m['is_processing'] = t in processing
    return m


@APP.post('/api/takes/{t}/review')
def review(t: str, body: dict):
    safeid(t)
    with LOCK:
        m = status(manifest(t))
        decision = body.get('decision')
        if m['status'] in ('recording', 'finalizing') or decision not in ('approved_pilot', 'test_saved', 'rejected', 'retake'):
            raise HTTPException(409, 'Invalid review')
        if decision == 'approved_pilot' and (
            m['status'] not in ('review', 'approved_pilot', 'test_saved')
            or not all(m.get('results', {}).get(r, {}).get('ok') for r in m['roles'])
        ):
            raise HTTPException(409, 'Incomplete take cannot be approved')
        m['status'] = decision
        m.setdefault('reviews', []).append({'decision': decision, 'notes': str(body.get('notes', '')), 'ms': now()})
        save(m)
        return m


@APP.patch('/api/takes/{t}')
def edit(t: str, body: dict):
    safeid(t)
    with LOCK:
        m = manifest(t)
        if m['status'] in ('recording', 'finalizing'):
            raise HTTPException(409, 'Active take')
        changes = {k: v for k, v in body.items() if k in ('notes', 'gloss', 'calibration_id', 'condition', 'posture', 'lux', 'participant', 'repetition')}
        if 'condition' in changes and changes['condition'] not in CONDITIONS:
            raise HTTPException(400, 'Invalid condition')
        m.setdefault('edits', []).append({'before': {k: m.get(k) for k in changes}, 'ms': now()})
        m.update(changes)
        save(m)
        return m


@APP.post('/api/takes/{t}/process')
def process_again(t: str):
    safeid(t)
    with LOCK:
        if manifest(t)['status'] in ('recording', 'finalizing'):
            raise HTTPException(409, 'Active take')
        queue_process(t)
    return {'queued': True}


@APP.get('/api/export.csv')
def export_csv():
    with LOCK:
        rows = [status(json.loads(p.read_text(encoding='utf-8'))) for p in TAKES.glob('*/manifest.json')]
        rows.sort(key=lambda m: m['created_ms'])
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([
            'take_id', 'created_ms', 'participant', 'gloss', 'repetition', 'mode',
            'condition', 'posture', 'height_cm', 'lux', 'calibration_id',
            'capture_tier', 'test_mode', 'status', 'roles', 'consent',
            'kinect_frames', 'leap_frames', 'rgb_fps_summary', 'pose_coverage_summary', 'notes'
        ])
        for m in rows:
            qr_path = TAKES / m['id'] / 'quality_report.json'
            qr = {}
            if qr_path.exists():
                try:
                    qr = json.loads(qr_path.read_text(encoding='utf-8'))
                except Exception:
                    pass
            rgb_fps = '; '.join(
                f"{r}:{qr.get('rgb', {}).get(r, {}).get('fps', '?')}"
                for r in PHONES if r in qr.get('rgb', {})
            )
            pose_cov = '; '.join(
                f"{r}:{qr.get('pose', {}).get(r, {}).get('body_detected_pct', '?')}%"
                for r in PHONES if r in qr.get('pose', {})
            )
            w.writerow([
                m['id'], m['created_ms'], m.get('participant', ''), m.get('gloss', ''),
                m.get('repetition', ''), m.get('mode', ''), m.get('condition', ''),
                m.get('posture', ''), m.get('height_cm', ''), m.get('lux', ''),
                m.get('calibration_id', ''), m.get('capture_tier', ''), m.get('test_mode', False),
                m.get('status', ''), '|'.join(m.get('roles', [])), m.get('consent', False),
                m.get('results', {}).get('kinect', {}).get('frames', ''),
                m.get('results', {}).get('leap', {}).get('frames', ''),
                rgb_fps, pose_cov, m.get('notes', '')
            ])
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type='text/csv',
            headers={'Content-Disposition': 'attachment; filename="isl_multi360_dataset_index.csv"'},
        )


@APP.get('/media/{t}/{path:path}')
def media(t: str, path: str):
    safeid(t)
    base = (TAKES / t).resolve()
    p = (base / path).resolve()
    if not p.is_relative_to(base) or not p.is_file() or p.suffix in ('.tmp', '.part'):
        raise HTTPException(404)
    return FileResponse(p)


from studio.db import StudioDB
from studio.routes import create_studio_router

STUDIO_DB = StudioDB(ROOT / 'studio.sqlite3')
STUDIO_DB.seed_vocabulary_from_glosses(load_glosses())
APP.include_router(create_studio_router(STUDIO_DB, ROOT, TAKES, takes, gettake))
