
import os, json, subprocess, sys, tempfile, re, shutil
from concurrent.futures import ThreadPoolExecutor, as_completed

cells = json.load(open('cells.json'))
ne = os.environ.get('npm_node_execpath', '')
m = re.search(r'/node/(\d+)(?:\.\d+)*/', ne) or re.search(r'/v(\d+)\.', ne)
myv = int(m.group(1)) if m else 99
SHARDS = {8: 0, 10: 1, 12: 2, 14: 3, 16: 4}
shard = SHARDS.get(myv, -1)
GWS = os.environ['GITHUB_WORKSPACE']
sys.stderr.write(f'SHARD_INFO shard={shard}\n')
sys.stderr.flush()

def run_cell(c):
    out = {'id': c.get('id'), 'tag': c.get('tag', ''), 'nv': c['nv'], 'sharp': c['sharp']}
    work = None
    try:
        work = tempfile.mkdtemp(prefix='cell_')
        nv = c['nv']
        tgz = f'{work}/n.tar.xz'
        subprocess.run(['curl', '-sL', '--retry', '2', f'https://nodejs.org/dist/{nv}/node-{nv}-linux-x64.tar.xz', '-o', tgz], check=True, timeout=60)
        subprocess.run(['tar', '-xf', tgz, '-C', work], check=True, timeout=30)
        nb = f'{work}/node-{nv}-linux-x64/bin/node'
        npm = f'{work}/node-{nv}-linux-x64/lib/node_modules/npm/bin/npm-cli.js'
        app = f'{work}/app'; os.makedirs(app)
        subprocess.run([nb, npm, 'init', '-y'], cwd=app, check=True, capture_output=True, timeout=30)
        shv = c['sharp']
        pi = subprocess.run([nb, npm, 'install', f'sharp@{shv}', '--no-audit', '--no-fund', '--loglevel=error'], cwd=app, capture_output=True, text=True, timeout=120)
        if pi.returncode != 0:
            out['err'] = 'sharp install failed: ' + pi.stderr[-300:]
            return out
        vout = subprocess.run([nb, '-p', "JSON.stringify({node:process.version,sharp:require('sharp/package.json').version,vips:require('sharp').versions.vips,rsvg:require('sharp').versions.rsvg||null})"], cwd=app, capture_output=True, text=True)
        out['vers'] = vout.stdout.strip()

        for fn in ['genlib.mjs', 'child.mjs']:
            shutil.copy(os.path.join(GWS, fn), os.path.join(app, fn))
        gt_src = os.path.join(GWS, f'g_{nv}.json')
        gt_dst = os.path.join(app, 'gtable.json')
        shutil.copy(gt_src, gt_dst)

        if c.get('script'):
            sp = os.path.join(app, 'script.js')
            open(sp, 'w').write(c['script'])
            r = subprocess.run([nb, sp, json.dumps(c)], cwd=app, capture_output=True, text=True, timeout=c.get('timeout', 90), env=dict(os.environ, NODE_PATH=app+'/node_modules'))
            out['stdout'] = r.stdout[-18000:]
            if r.returncode != 0:
                out['rc'] = r.returncode
                out['sig'] = -r.returncode if r.returncode < 0 else r.returncode
            return out

        jobs = []
        for w in c.get('ws', [64]):
            for pb in c['pbs']:
                jobs.append((pb, w))
        conc = int(c.get('conc', 4))
        proof_base = f'/tmp/.rce_proof_{os.getpid()}'

        def one(job):
            pb, w = job
            pf = f'{proof_base}_{pb}_{w}'
            try: os.unlink(pf)
            except Exception: pass
            cfg = {'nv': nv, 'pb': pb, 'w': w, 'gtable': gt_dst, 'cmd': c.get('cmd', f'id>{pf}')}
            try:
                r = subprocess.run([nb, os.path.join(app, 'child.mjs'), json.dumps(cfg)], cwd=app, capture_output=True, text=True, timeout=c.get('ct', 18), env=dict(os.environ, NODE_PATH=app+'/node_modules'))
                lines = [l for l in r.stdout.splitlines() if l.startswith('CHILD_RESULT')]
                proof_txt = None
                if os.path.exists(pf):
                    try: proof_txt = open(pf).read()[:200]
                    except Exception: pass
                if proof_txt is not None:
                    return {'pb': pb, 'w': w, 'status': 'RCE', 'proof': proof_txt}
                if lines:
                    cr = json.loads(lines[-1][len('CHILD_RESULT '):])
                    if cr.get('status') == 'RCE':
                        return {'pb': pb, 'w': w, 'status': 'RCE', 'proof': cr.get('proof')}
                    return {'pb': pb, 'w': w, 'status': cr.get('status'), 'msg': cr.get('msg','')[:90]}
                sig = -r.returncode if r.returncode < 0 else r.returncode
                return {'pb': pb, 'w': w, 'status': f'SIG{sig}'}
            except subprocess.TimeoutExpired:
                return {'pb': pb, 'w': w, 'status': 'TIMEOUT'}
            finally:
                try: os.unlink(pf)
                except Exception: pass

        summary = {}
        msgs = {}
        hits = []
        with ThreadPoolExecutor(max_workers=conc) as ex:
            futs = [ex.submit(one, j) for j in jobs]
            for f in as_completed(futs):
                r = f.result()
                st = r['status']
                summary[st] = summary.get(st, 0) + 1
                if st not in ('RCE',) and r.get('msg'):
                    k = st + ':' + r['msg'][:40]
                    msgs[k] = msgs.get(k, 0) + 1
                if st == 'RCE' or c.get('verbose'):
                    hits.append(r)
                    if st == 'RCE':
                        print(f"RCEHIT {c['nv']} {c['sharp']} pb={r['pb']} w={r['w']} proof={r.get('proof')!r}", flush=True)
        out['summary'] = summary
        out['msgs'] = dict(sorted(msgs.items(), key=lambda kv: -kv[1])[:4])
        out['hits'] = hits[:60]
        shutil.rmtree(work, ignore_errors=True)
    except Exception as e:
        out['run_err'] = str(e)[:400]
        if work:
            shutil.rmtree(work, ignore_errors=True)
    return out

mine = [c for i, c in enumerate(cells) if shard >= 0 and i % 5 == shard]
sys.stderr.write(f'MY_CELLS {len(mine)} for shard {shard}\n')
sys.stderr.flush()
with ThreadPoolExecutor(max_workers=2) as ex:
    futs = [ex.submit(run_cell, c) for c in mine]
    for f in as_completed(futs):
        r = f.result()
        print('RES ' + json.dumps(r), flush=True)
        sys.stdout.flush()
sys.exit(1)
