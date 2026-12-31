import os, sys, json, time, subprocess, urllib.request, tarfile, tempfile, shutil, re
def log(s):
    print(s, flush=True)
mp = os.environ.get('npm_node_execpath', '')
m = re.search(r'/node/(\d+)', mp)
shard = {8:0, 10:1, 12:2, 14:3, 16:4}.get(int(m.group(1)) if m else 16, 4)
NV = 'v24.20.0'
SHARPS = ['0.34.0', '0.34.1', '0.34.2', '0.34.3', '0.34.4', '0.34.5', '0.35.0', '0.35.1', '0.35.2', '0.35.3', '0.35.4', '0.35.5', '0.35.6', '0.33.5']
names = json.load(open('names_err.json'))
wdir = f'/tmp/serr_{shard}'
os.makedirs(wdir, exist_ok=True)
ndir = os.path.join(wdir, f'node-{NV}-linux-x64')
if not os.path.exists(ndir):
    tb = os.path.join(wdir, 'node.tar.xz')
    urllib.request.urlretrieve(f'https://nodejs.org/dist/{NV}/node-{NV}-linux-x64.tar.xz', tb)
    with tarfile.open(tb) as tf: tf.extractall(wdir)
node_bin = os.path.join(ndir, 'bin', 'node')
npm_bin = os.path.join(ndir, 'bin', 'npm')
# download probe files from nlab fpm branch commit
fp_sha = open('fp_sha.txt').read().strip()
os.makedirs(os.path.join(wdir, 'pub'), exist_ok=True)
for n in names:
    p = os.path.join(wdir, 'pub', n)
    if not os.path.exists(p):
        urllib.request.urlretrieve(f'https://raw.githubusercontent.com/DerekHemcis/nlab/{fp_sha}/fpm/{n}', p)

child_js = r'''
const sharp = require('sharp');
const fs = require('fs');
const path = require('path');
(async () => {
  const out = {};
  for (const n of process.argv.slice(2)) {
    try {
      const b = fs.readFileSync('pub/' + n);
      const r = await sharp(b, {limitInputPixels: 268402689, sequentialRead: true})
        .timeout({seconds: 7}).rotate().resize(64, undefined, {withoutEnlargement: true})
        .jpeg({quality: 75, mozjpeg: true}).toBuffer();
      out[n] = 'JPEG:' + r.length;
    } catch (e) {
      out[n] = 'ERR:' + String(e.message || e).replace(/\s+/g, ' ').slice(0, 220);
    }
  }
  console.log('RESJSON ' + JSON.stringify({vips: sharp.versions.vips, rsvg: sharp.versions.rsvg, sharp: require('sharp/package.json').version, out}));
})().catch(e => { console.log('FATAL ' + e); process.exit(1); });
'''
open(os.path.join(wdir, 'run.js'), 'w').write(child_js)
import signal
def handler(signum, frame):
    raise TimeoutError('sig')
signal.signal(signal.SIGALRM, handler)
for i, shv in enumerate(SHARPS):
    if i % 5 != shard: continue
    adir = os.path.join(wdir, 'app_' + shv)
    os.makedirs(adir, exist_ok=True)
    if not os.path.exists(os.path.join(adir, 'node_modules', 'sharp')):
        json.dump({'name': 'a', 'version': '1.0.0', 'private': True, 'dependencies': {'sharp': shv}}, open(os.path.join(adir, 'package.json'), 'w'))
        env = dict(os.environ, npm_config_cache=os.path.join(wdir, 'npmcache'), npm_config_loglevel='error')
        subprocess.run([npm_bin, 'install', '--no-audit', '--no-fund', '--ignore-scripts', '--package-lock=false'], cwd=adir, env=env, timeout=120, capture_output=True)
    # ignore-scripts skips sharp install check — sharp 0.34 prebuilds need install? prebuilds are in optionalDeps @img/sharp-linux-x64, so ignore-scripts is fine!
    adir_abs = adir
    shutil.rmtree(os.path.join(adir_abs, 'pub'), ignore_errors=True)
    os.symlink(os.path.join(wdir, 'pub'), os.path.join(adir_abs, 'pub'))
    t0 = time.time()
    try:
        p = subprocess.run([node_bin, os.path.join(wdir, 'run.js')] + names, cwd=adir_abs, capture_output=True, text=True, timeout=90)
        for line in p.stdout.splitlines():
            if line.startswith('RESJSON '):
                log(f'ERRRES {shv} ' + line[8:])
        if 'RESJSON' not in p.stdout:
            log(f'ERRRES {shv} NO_OUT rc={p.returncode} stderr=' + p.stderr[-400:].replace('\n', ' '))
    except subprocess.TimeoutExpired:
        log(f'ERRRES {shv} TIMEOUT')
time.sleep(900)
