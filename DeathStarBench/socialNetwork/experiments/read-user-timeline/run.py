import argparse
import csv
import datetime
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import urllib.parse
import urllib.request

HERE = Path(__file__).resolve().parent
SOCIAL = HERE.parent.parent
REPO = SOCIAL.parent.parent
WRK = SOCIAL.parent / 'wrk2' / 'wrk'
COMPOSE = ['docker', 'compose', '-p', 'socialnetwork', '-f', str(SOCIAL / 'docker-compose.read-user-timeline.yml')]
URL = 'http://localhost:8080/wrk2-api/user-timeline/read?user_id=0&start=0&stop=10'


def output(command):
    return subprocess.check_output(command, cwd=SOCIAL, text=True).strip()


def containers():
    ids = output(COMPOSE + ['ps', '-aq']).split()
    return json.loads(output(['docker', 'inspect', *ids])) if ids else []


def state():
    values = {}
    for service, database, collection in [
        ('user-timeline-mongodb', 'user-timeline', 'user-timeline'),
        ('post-storage-mongodb', 'post', 'post'),
    ]:
        code = f'db.getSiblingDB("{database}").getCollection("{collection}").countDocuments({{}})'
        values[service] = int(output(COMPOSE + ['exec', '-T', service, 'mongo', '--quiet', '--eval', code]))
    values['user-timeline-redis'] = int(output(COMPOSE + ['exec', '-T', 'user-timeline-redis', 'redis-cli', 'DBSIZE']))
    if any(values.values()):
        raise RuntimeError(f'Databases are not empty: {values}')
    return values


def cgroup(pid):
    for line in Path(f'/proc/{pid}/cgroup').read_text().splitlines():
        if line.startswith('0::'):
            return Path('/sys/fs/cgroup') / line[3:].lstrip('/')
    raise RuntimeError('This runner requires cgroup v2')


def counters(path):
    return {key: int(value) for key, value in (line.split() for line in path.read_text().splitlines())}


def sample(groups, process):
    row = {'time_ns': time.time_ns(), 'monotonic_ns': time.monotonic_ns(), 'containers': {}}
    for service, group in groups.items():
        row['containers'][service] = {
            'cpu': counters(group / 'cpu.stat'),
            'memory_bytes': int((group / 'memory.current').read_text()),
            'memory_events': counters(group / 'memory.events'),
        }
    try:
        stat = Path(f'/proc/{process.pid}/stat').read_text().split(') ', 1)[1].split()
        row['generator'] = {'cpu_ticks': int(stat[11]) + int(stat[12]), 'rss_bytes': int(stat[21]) * os.sysconf('SC_PAGE_SIZE')}
    except FileNotFoundError:
        row['generator'] = None
    return row


def interrupted(signum, frame):
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    parser = argparse.ArgumentParser()
    parser.add_argument('--rates', nargs='+', type=int, default=[100, 252, 500, 1000, 2000, 4000])
    parser.add_argument('--duration', type=int, default=40)
    parser.add_argument('--pause', type=int, default=10)
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--connections', type=int, default=64)
    parser.add_argument('--reset', action='store_true')
    args = parser.parse_args()
    if args.duration <= 10 or args.pause < 0 or args.threads < 1 or args.connections % args.threads or args.connections < args.threads or min(args.rates) < args.threads or any(rate % args.threads for rate in args.rates):
        parser.error('Require duration >10s, pause >=0, positive threads, connections divisible by threads, rates >= threads and divisible by threads')
    if not WRK.is_file():
        parser.error(f'Build {WRK} first')
    result_dir = HERE / 'results' / datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    result_dir.mkdir(parents=True)
    print(f'Results: {result_dir}', flush=True)
    with (result_dir / 'compose.log').open('w') as log:
        if args.reset:
            subprocess.run(COMPOSE + ['down', '--volumes', '--remove-orphans'], stdout=log, stderr=subprocess.STDOUT, check=True)
        subprocess.run(COMPOSE + ['up', '-d', '--no-build'], stdout=log, stderr=subprocess.STDOUT, check=True)
    deadline = time.monotonic() + 90
    while True:
        try:
            with urllib.request.urlopen(URL, timeout=5) as response:
                if response.status != 200:
                    raise RuntimeError(f'Readiness HTTP {response.status}')
            break
        except Exception:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)
    initial = containers()
    if len(initial) != 8:
        raise RuntimeError(f'Expected 8 containers, found {len(initial)}')
    groups = {}
    metadata = {'arguments': vars(args), 'url': URL, 'commit': output(['git', 'rev-parse', 'HEAD']), 'submodule': output(['git', 'submodule', 'status']), 'containers': []}
    for container in initial:
        service = container['Config']['Labels']['com.docker.compose.service']
        host = container['HostConfig']
        if (host['NanoCpus'], host['Memory'], host['MemorySwap']) != (1000000000, 1073741824, 1073741824):
            raise RuntimeError(f'Unexpected resource limits for {service}')
        groups[service] = cgroup(container['State']['Pid'])
        metadata['containers'].append({'service': service, 'id': container['Id'], 'image': container['Image'], 'nano_cpus': host['NanoCpus'], 'memory': host['Memory'], 'memory_swap': host['MemorySwap']})
    metadata['empty_before'] = state()
    (result_dir / 'metadata.json').write_text(json.dumps(metadata, indent=2))
    (result_dir / 'compose.resolved.yml').write_text(output(COMPOSE + ['config']) + '\n')
    (result_dir / 'working-tree.diff').write_text(output(['git', 'diff']) + '\n')
    (result_dir / 'jaeger-cpp.yml').write_bytes((SOCIAL / 'config/jaeger-config.yml').read_bytes())
    (result_dir / 'jaeger-nginx.json').write_bytes((SOCIAL / 'nginx-web-server/jaeger-config.json').read_bytes())
    for name in ['run.py', 'request.lua']:
        (result_dir / name).write_bytes((HERE / name).read_bytes())
    print('Verified: 8 containers, 1 CPU and 1 GiB each, swap disabled, databases empty', flush=True)
    results = []
    for index, rate in enumerate(args.rates):
        stage = result_dir / f'{index + 1:02d}-{rate}rps'
        stage.mkdir()
        command = [str(WRK), f'-t{args.threads}', f'-c{args.connections}', f'-d{args.duration}s', f'-R{rate}', '-D', 'fixed', '-L', '-r', '-s', str(HERE / 'request.lua'), URL]
        (stage / 'command.json').write_text(json.dumps(command, indent=2))
        print(f'START rate={rate} effective_rate={rate // args.threads * args.threads} duration={args.duration}s', flush=True)
        start_us = time.time_ns() // 1000
        with (stage / 'wrk.log').open('w') as log, (stage / 'metrics.jsonl').open('w') as metrics:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
            expires = time.monotonic() + args.duration + 30
            try:
                while True:
                    metrics.write(json.dumps(sample(groups, process)) + '\n')
                    metrics.flush()
                    if process.poll() is not None:
                        break
                    if time.monotonic() > expires:
                        raise TimeoutError('wrk2 exceeded the external watchdog deadline')
                    time.sleep(1)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
        end_us = time.time_ns() // 1000
        text = (stage / 'wrk.log').read_text()
        match = re.search(r'^RESULT (.+)$', text, re.MULTILINE)
        if process.returncode != 0 or not match:
            raise RuntimeError(f'wrk2 failed; inspect {stage / "wrk.log"}')
        row = json.loads(match[1])
        sent = int(re.search(r'^Sent (\d+) requests', text, re.MULTILINE)[1])
        row.update(nominal_rps=rate, effective_rps=rate // args.threads * args.threads, sent=sent, outstanding_at_stop=sent - row['completed'], achieved_rps=row['completed'] * 1000000 / row['duration_us'], start_us=start_us, end_us=end_us)
        row['status_check_passed'] = row['completed'] > 0 and row['http_200'] == row['completed'] and row['http_other'] == 0
        results.append(row)
        (stage / 'summary.json').write_text(json.dumps(row, indent=2))
        with (result_dir / 'summary.csv').open('w') as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=list(row))
            writer.writeheader()
            writer.writerows(results)
        current = containers()
        (stage / 'health.json').write_text(json.dumps([{'name': c['Name'], 'state': c['State'], 'restarts': c['RestartCount']} for c in current], indent=2))
        if len(current) != 8 or any(not c['State']['Running'] or c['State']['OOMKilled'] or c['RestartCount'] for c in current):
            raise RuntimeError('Container failure during workload; see health.json')
        print(f'END rate={rate} achieved={row["achieved_rps"]:.2f} HTTP200={row["http_200"]}/{row["completed"]} outstanding={row["outstanding_at_stop"]} p99_ms={row["p99_us"] / 1000:.3f}', flush=True)
        if index + 1 < len(args.rates):
            print(f'PAUSE {args.pause}s', flush=True)
            time.sleep(args.pause)
        query = urllib.parse.urlencode({'service': 'nginx-web-server', 'start': start_us, 'end': end_us, 'limit': 5})
        try:
            with urllib.request.urlopen('http://localhost:16686/api/traces?' + query, timeout=10) as response:
                (stage / 'traces.sample.json').write_bytes(response.read())
        except Exception as error:
            (stage / 'traces.error.txt').write_text(str(error))
    metadata['empty_after'] = state()
    (result_dir / 'metadata.json').write_text(json.dumps(metadata, indent=2))
    print(f'DONE: {result_dir / "summary.csv"}', flush=True)


if __name__ == '__main__':
    main()
