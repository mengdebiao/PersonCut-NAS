"""Isolated browser fixture: tiny synthetic clips and the real cleanup worker."""
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

from personcut.app import create_app
from personcut.config import Config

root = Path(os.environ['FIXTURE_ROOT'])
root.mkdir(parents=True, exist_ok=True)
app = create_app(Config(data=root / 'data', storage_root=root, password='', workers=True))
store, runtime = app.state.store, app.state.runtime
store.set_settings(store.settings() | {'auto_scan': False, 'delete_originals': False})


def make(source, name, *, hits=True, completed=True):
    path = Path(source['path']) / name
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=blue:size=160x90:rate=10',
                    '-t', '4', '-c:v', 'libx264', str(path)], check=True)
    old = time.time() - 600
    os.utime(path, (old, old))
    value = path.stat()
    file = store.observe_file(source['id'], name, str(path), value.st_size, value.st_mtime_ns, 0)
    if completed:
        runtime.analyzer = SimpleNamespace(analyze=lambda *a, **k: dict(
            frames=4, reviewed_frames=4, target_frames=1 if hits else 0,
            target_times={'person': [1] if hits else []}, segments=[(0, 4)] if hits else []))
        store.enqueue(file['id'])
        task = store.claim_task()
        paused = store.paused()
        store.set_paused(False)
        try:
            runtime.process(task)
        finally:
            store.set_paused(paused)
        assert store.list_tasks()['items'][0]['status'] == 'completed'
    return file


for camera in ['卧室', '客厅']:
    directory = root / camera
    directory.mkdir(exist_ok=True)
    source = store.save_source(dict(name=camera + '摄像头', camera=camera, path=str(directory),
                                    output_path=str(root / 'out'), enabled=True, recursive=False,
                                    rules={'delete_originals': False}))
    if camera == '卧室':
        bedroom = source
        make(source, '已处理-保留片段.mp4')
        bad = make(source, '已处理-片段损坏.mp4')
        make(source, '已处理-无目标.mp4', hits=False)
        make(source, '新录像-尚未处理.mp4', completed=False)
    else:
        make(source, '已处理-暂不清理.mp4')
clip = next(c for c in store.list_clips()['items'] if c['file_id'] == bad['id'])
(Path(clip['output_root']) / clip['path']).write_bytes(b'broken')
store.set_paused(True)


@app.post('/fixture/late')
def late_recording():
    return make(bedroom, '预览后完成的新录像.mp4')
