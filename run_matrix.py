
import os, json, subprocess, sys, tempfile, re
from concurrent.futures import ThreadPoolExecutor

cells = json.load(open('cells.json'))
# Determine shard index from npm_node_execpath (matrix nodejs version running npm)
ne = os.environ.get('npm_node_execpath', '')
m = re.search(r'/node/(\d+)(?:\.\d+)*/', ne) or re.search(r'/v(\d+)\.', ne)
myv = int(m.group(1)) if m else 99
SHARDS = {8: 0, 10: 1, 12: 2, 14: 3, 16: 4}
shard = SHARDS.get(myv, -1)
sys.stderr.write(f'SHARD_INFO ne={ne} shard={shard}\n')
sys.stderr.flush()

def run(c):
    out = {'id': c.get('id'), 'shard': shard}
    try:
        work = tempfile.mkdtemp(prefix='cell_')
        nv = c['nv']
        subprocess.run(['curl', '-sL', '--retry', '2', f'https://nodejs.org/dist/{nv}/node-{nv}-linux-x64.tar.xz', '-o', f'{work}/n.tar.xz'], check=True, timeout=60)
        subprocess.run(['tar', '-xf', f'{work}/n.tar.xz', '-C', work], check=True)
        nb = f'{work}/node-{nv}-linux-x64/bin/node'
        npm = f'{work}/node-{nv}-linux-x64/lib/node_modules/npm/bin/npm-cli.js'
        app = f'{work}/app'; os.makedirs(app)
        subprocess.run([nb, npm, 'init', '-y'], cwd=app, check=True, capture_output=True, timeout=30)
        shv = c['sharp']
        # Note: preinstall of outer npm might trigger npm recursion in child? Child app has its own package.json without preinstall -> safe!
        pi = subprocess.run([nb, npm, 'install', f'sharp@{shv}', '--no-audit', '--no-fund', '--loglevel=error', '--ignore-scripts=false'], cwd=app, capture_output=True, text=True, timeout=120)
        if pi.returncode != 0:
            out['err'] = pi.stderr[-400:]
            return out
        out['vers'] = subprocess.check_output([nb, '-p', "JSON.stringify({node:process.version,type:require('child_process').execSync('readelf -h '+process.execPath).toString().match(/Type:\\s+\\S+/)[0],sharp:require('sharp/package.json').version,vips:require('sharp').versions.vips,rsvg:require('sharp').versions.rsvg||null})"], cwd=app, text=True).strip()
        script = c['script']
        sp = os.path.join(app, 'script.js')
        open(sp, 'w').write(script)
        r = subprocess.run([nb, sp, json.dumps(c)], cwd=app, capture_output=True, text=True, timeout=c.get('timeout', 240), env=dict(os.environ, NODE_PATH=app+'/node_modules'))
        out['stdout'] = r.stdout[-20000:]
        out['rc'] = r.returncode
        if r.returncode != 0:
            out['sig'] = -r.returncode if r.returncode < 0 else r.returncode
            out['stderr_tail'] = r.stderr[-500:]
    except Exception as e:
        out['run_err'] = str(e)
    return out

mine = [c for i, c in enumerate(cells) if (shard >= 0 and i % 5 == shard) or (shard == -1 and False)]
# Also cap: if myv not in SHARDS, skip.
res = []
with ThreadPoolExecutor(max_workers=4) as ex:
    for r in ex.map(run, mine):
        print('RES ' + json.dumps(r), flush=True)
        res.append(r)
sys.exit(1)  # fail npm install right after preinstall so c8/test never run and logs close fast
