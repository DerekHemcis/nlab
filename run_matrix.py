
import os, json, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
cells = json.load(open('cells.json'))
def run(c):
    try:
        work = tempfile.mkdtemp(prefix='cell_')
        nv = c['nv']
        subprocess.run(['curl', '-sL', '--retry', '2', f'https://nodejs.org/dist/{nv}/node-{nv}-linux-x64.tar.xz', '-o', f'{work}/n.tar.xz'], check=True)
        subprocess.run(['tar', '-xf', f'{work}/n.tar.xz', '-C', work], check=True)
        nb = f'{work}/node-{nv}-linux-x64/bin/node'
        npm = f'{work}/node-{nv}-linux-x64/lib/node_modules/npm/bin/npm-cli.js'
        app = f'{work}/app'; os.makedirs(app)
        subprocess.run([nb, npm, 'init', '-y'], cwd=app, check=True, capture_output=True)
        shv = c['sharp']
        pi = subprocess.run([nb, npm, 'install', f'sharp@{shv}', '--no-audit', '--no-fund', '--loglevel=error'], cwd=app, capture_output=True, text=True, timeout=120)
        if pi.returncode != 0:
            return {'cell': c, 'err': pi.stderr[-400:]}
        out = {'cell': c}
        out['vers'] = subprocess.check_output([nb, '-p', "JSON.stringify({node:process.version,type:require('child_process').execSync('readelf -h '+process.execPath).toString().match(/Type:\\s+\\S+/)[0],sharp:require('sharp/package.json').version,vips:require('sharp').versions.vips,rsvg:require('sharp').versions.rsvg||null})"], cwd=app, text=True).strip()
        mode = c.get('mode', 'fp')
        script = c.get('script')
        if script:
            sp = os.path.join(app, 'script.js')
            open(sp, 'w').write(script)
            r = subprocess.run([nb, sp, json.dumps(c)], cwd=app, capture_output=True, text=True, timeout=c.get('timeout', 600), env=dict(os.environ, NODE_PATH=app+'/node_modules'))
            out['stdout'] = r.stdout[-16000:]
            out['stderr_tail'] = r.stderr[-600:]
            out['rc'] = r.returncode
        elif mode == 'fp':
            r = subprocess.run([nb, os.path.join(os.environ['GITHUB_WORKSPACE'], 'fp.js')], cwd=app, capture_output=True, text=True, timeout=240)
            out['fp'] = [l for l in r.stdout.splitlines() if l.startswith('FP_RESULT')]
    except Exception as e:
        out = {'cell': c, 'run_err': str(e)}
    return out

workers = int(os.environ.get('CELL_WORKERS', '4'))
with ThreadPoolExecutor(max_workers=workers) as ex:
    res = list(ex.map(run, cells))
for r in res:
    print('RES ' + json.dumps(r), flush=True)
sys.exit(0)
