#!/usr/bin/env python3
"""Launch a shell-free local command independently of a chat/tool connection."""
import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def save(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2))
    temporary.replace(path)


def worker(folder):
    path = folder / 'job.json'
    data = json.loads(path.read_text())
    data.update(pid=os.getpid(), status='running', started_at=now())
    save(path, data)
    try:
        with (folder / 'output.log').open('a') as output:
            process = subprocess.Popen(data['command'], cwd=data['cwd'],
                                       stdin=subprocess.DEVNULL, stdout=output, stderr=output)
            data['command_pid'] = process.pid
            save(path, data)
            code = process.wait()
        data.update(status='passed' if code == 0 else 'failed', exit_code=code)
    except Exception as exc:
        data.update(status='failed', error=repr(exc), exit_code=1)
    data['finished_at'] = now()
    save(path, data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'status', '_worker'])
    parser.add_argument('job_dir', type=Path)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    folder = args.job_dir.resolve()
    if args.action == '_worker':
        worker(folder)
    elif args.action == 'start':
        command = args.command
        if command[:1] == ['--']:
            command = command[1:]
        if not command:
            parser.error('Provide a command after --')
        folder.mkdir(parents=True, exist_ok=False)
        save(folder / 'job.json', {'status': 'starting', 'command': command,
                                  'cwd': str(Path.cwd()), 'created_at': now()})
        with (folder / 'worker.log').open('a') as output:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()),
                                        '_worker', str(folder)],
                                       stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                       start_new_session=True)
        print(json.dumps({'pid': process.pid, 'job_dir': str(folder),
                          'status_command': [sys.executable, str(Path(__file__).resolve()), 'status', str(folder)]}))
    else:
        data = json.loads((folder / 'job.json').read_text())
        if data['status'] == 'running':
            try:
                os.kill(data['pid'], 0)
            except ProcessLookupError:
                data['status'] = 'interrupted'
        print(json.dumps(data, indent=2))
        output = folder / 'output.log'
        if output.exists():
            with output.open('rb') as log:
                log.seek(max(0, output.stat().st_size - 3000))
                print(log.read().decode(errors='replace'))


if __name__ == '__main__':
    main()
