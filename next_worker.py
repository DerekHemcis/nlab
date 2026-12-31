import os, sys, json, time, subprocess, urllib.request, tarfile, shutil, re, signal
from concurrent.futures import ThreadPoolExecutor
def log(s): print(s, flush=True)
NV = 'v24.20.0'
SHARPS = ['0.34.0', '0.34.1', '0.34.2', '0.34.3', '0.34.4', '0.34.5', '0.35.0', '0.35.1', '0.35.2', '0.35.3', '0.35.4', '0.35.5', '0.35.6', '0.33.5']
names = json.load(open('names_err.json'))
wdir = '/tmp/serr2'
os.makedirs(wdir, exist_ok=True)
ndir = os.path.join(wdir, f'node-{NV}-linux-x64')
if not os.path.exists(ndir):
    tb = os.path.join(wdir, 'node.tar.xz')
    urllib.request.urlretrieve(f'https://nodejs.org/dist/{NV}/node-{NV}-linux-x64.tar.xz', tb)
    with tarfile.open(tb) as tf: tf.extractall(wdir)
node_bin = os.path.join(ndir, 'bin', 'node')
npm_bin = os.path.join(ndir, 'bin', 'npm')
fp_sha = open('fp_sha.txt').read().strip()
os.makedirs(os.path.join(wdir, 'pub'), exist_ok=True)
for n in names:
    p = os.path.join(wdir, 'pub', n)
    if not os.path.exists(p):
        urllib.request.urlretrieve(f'https://raw.githubusercontent.com/DerekHemcis/nlab/{fp_sha}/fpm/{n}', p)
child_js = r"""
const sharp = require(process.cwd() + '/node_modules/sharp');
const fs = require('fs');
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
      out[n] = 'ERR:' + String(e.message || e).replace(/\s+/g, ' ').slice(0, 240);
    }
  }
  console.log('RESJSON ' + JSON.stringify({vips: sharp.versions.vips, rsvg: sharp.versions.rsvg, sharp: require(process.cwd() + '/node_modules/sharp/package.json').version, out}));
})().catch(e => { console.log('FATAL ' + e); process.exit(1); });
"""
open(os.path.join(wdir, 'run.js'), 'w').write(child_js)
def run_one(shv):
    adir = os.path.join(wdir, 'app_' + shv)
    os.makedirs(adir, exist_ok=True)
    if not os.path.exists(os.path.join(adir, 'node_modules', 'sharp')):
        json.dump({'name': 'a', 'version': '1.0.0', 'private': True, 'dependencies': {'sharp': shv}}, open(os.path.join(adir, 'package.json'), 'w'))
        env = dict(os.environ, npm_config_cache=os.path.join(wdir, 'npmcache_' + shv), npm_config_loglevel='error')
        p0 = subprocess.run([npm_bin, 'install', '--no-audit', '--no-fund', '--package-lock=false'], cwd=adir, env=env, timeout=120, capture_output=True)
        if not os.path.exists(os.path.join(adir, 'node_modules', 'sharp')):
            return f'ERRRES {shv} NPM_FAIL ' + p0.stderr.decode()[-300:]
    pubdst = os.path.join(adir, 'pub')
    if not os.path.exists(pubdst):
        os.symlink(os.path.join(wdir, 'pub'), pubdst)
    try:
        p = subprocess.run([node_bin, os.path.join(wdir, 'run.js')] + names, cwd=adir, capture_output=True, text=True, timeout=60)
        for line in p.stdout.splitlines():
            if line.startswith('RESJSON '):
                return f'ERRRES {shv} ' + line[8:]
        return f'ERRRES {shv} NO_OUT rc={p.returncode} err=' + p.stderr[-300:].replace('\n', ' ')
    except subprocess.TimeoutExpired:
        return f'ERRRES {shv} TIMEOUT'
with ThreadPoolExecutor(max_workers=4) as ex:
    for s in ex.map(run_one, SHARPS):
        log(s)
sys.exit(1)
