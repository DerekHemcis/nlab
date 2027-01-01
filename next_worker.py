
import sys, json, os, subprocess, tempfile, base64
from concurrent.futures import ThreadPoolExecutor
cells = json.load(open('cells.json'))
def run(c):
    nv = c['nv']; shv = c['sharp']
    work = tempfile.mkdtemp(prefix='fpw_')
    try:
        subprocess.run(['curl', '-sL', f'https://nodejs.org/dist/{nv}/node-{nv}-linux-x64.tar.xz', '-o', f'{work}/n.tar.xz'], check=True)
        subprocess.run(['tar', '-xf', f'{work}/n.tar.xz', '-C', work], check=True)
        nb = f'{work}/node-{nv}-linux-x64/bin/node'
        npm = f'{work}/node-{nv}-linux-x64/lib/node_modules/npm/bin/npm-cli.js'
        app = f'{work}/app'; os.makedirs(app)
        open(f'{app}/package.json', 'w').write('{"name":"f","version":"1.0.0"}')
        p = subprocess.run([nb, npm, 'install', f'sharp@{shv}', '--no-audit', '--no-fund', '--loglevel=error'], cwd=app, capture_output=True, text=True, timeout=240)
        if p.returncode != 0:
            return {'id': c['id'], 'err': p.stderr[-200:]}
        for name, b64 in c['files'].items():
            open(f'{app}/{name}', 'wb').write(base64.b64decode(b64))
        res = {'id': c['id'], 'nv': nv, 'sharp': shv, 'per': {}}
        for name in c['names']:
            r = subprocess.run([nb, '-e', (
                'const sharp = require("sharp"), fs = require("fs");'
                'sharp(fs.readFileSync("' + name + '"), {}).timeout({seconds: 7}).rotate().resize(64, undefined, {withoutEnlargement: true}).jpeg({quality: 75, mozjpeg: true}).toBuffer().then(r => {'
                '  console.log("OK_" + r.length);'
                '  console.error("VERS " + JSON.stringify(sharp.versions));'
                '}).catch(e => { console.log("RAW_" + e.message.slice(0,70).replace(/\\s+/g," ")); });'
            )], cwd=app, capture_output=True, text=True, timeout=20)
            out = r.stdout.strip()
            res['per'][name] = out if out else f'CRASH{r.returncode}'
            for l in r.stderr.splitlines():
                if l.startswith('VERS '):
                    res['vers'] = json.loads(l[5:])
        return res
    except Exception as e:
        return {'id': c['id'], 'exc': str(e)}
with ThreadPoolExecutor(max_workers=5) as ex:
    for r in ex.map(run, cells):
        print('FPRES ' + json.dumps(r), flush=True)
sys.exit(0)
