"""Check actual video coverage without accepting truncated or damaged recordings."""

import struct
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from personcut.config import DEFAULTS, Config
from personcut.detector import Analyzer
from personcut.media import Interrupted, probe, probe_video_end
from personcut.store import Store
from personcut.worker import Runtime


def declare_duration(path, seconds):
    """Keep every encoded packet intact but inflate the MP4 duration headers."""
    data = bytearray(path.read_bytes())

    def visit(start, end):
        while start + 8 <= end:
            size, kind = struct.unpack_from('>I4s', data, start)
            assert 8 <= size <= end - start
            if kind in (b'moov', b'trak', b'mdia'):
                visit(start + 8, start + size)
            elif kind in (b'mvhd', b'mdhd'):
                assert data[start + 8] == 0
                timescale = struct.unpack_from('>I', data, start + 20)[0]
                struct.pack_into('>I', data, start + 24, int(seconds * timescale))
            elif kind == b'tkhd':
                assert data[start + 8] == 0
                struct.pack_into('>I', data, start + 28, int(seconds * 1000))
            start += size

    visit(0, len(data))
    path.write_bytes(data)


@pytest.fixture
def recording(tmp_path):
    path = tmp_path / '00_20261028120000_20261028120014.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=size=160x90:rate=10',
                    '-t', '4', '-c:v', 'libx264', '-movflags',
                    'empty_moov+frag_keyframe+default_base_moof', str(path)], check=True)
    declare_duration(path, 14)
    assert probe(path)['duration'] == pytest.approx(14)
    return path


def analyzer():
    result = Analyzer(Path('unused'), 1)
    # Only replace model inference; decoding, sampling, coverage checks and merging are real.
    result.models = {name: SimpleNamespace(height=size, width=size,
                                          detect=lambda *args: frozenset({'person'}))
                     for name, size in [('yolox-m', 640), ('yolox-tiny', 416)]}
    return result


@pytest.mark.parametrize('mode', ['smart', 'fine'])
def test_stale_duration_uses_real_video_end_and_clamps_exports(recording, mode):
    result = analyzer().analyze(recording, 14, DEFAULTS | {'mode': mode}, lambda: None,
                                lambda *args: None, targets=['person'])
    assert result['frames'] == 4
    assert len(result['segments']) == 1
    assert result['segments'][0] == pytest.approx((0, 4))
    assert result['timeline']['status'] == 'adjusted'
    assert result['timeline']['declared_seconds'] == 14
    assert result['timeline']['video_seconds'] == pytest.approx(4)


def test_truncated_payload_is_rejected_even_with_stale_duration(recording):
    data = recording.read_bytes()
    payload = data.index(b'mdat') + 4
    recording.write_bytes(data[:payload + (len(data) - payload) // 2])
    with pytest.raises(RuntimeError, match='解码|采样|时间线'):
        analyzer().analyze(recording, 14, DEFAULTS, lambda: None, lambda *args: None, targets=['person'])


def test_video_tail_probe_obeys_cancellation(recording):
    def cancel():
        raise Interrupted(cancelled=True)

    with pytest.raises(Interrupted):
        probe_video_end(recording, 14, cancel)


def test_video_tail_probe_times_out_and_reaps_the_process(recording):
    popen = subprocess.Popen
    processes = []

    def delayed(command, **kwargs):
        process = popen([sys.executable, '-c', 'import time; time.sleep(10)'], **kwargs)
        processes.append(process)
        return process

    start = time.monotonic()
    with patch('personcut.media.subprocess.Popen', side_effect=delayed):
        with pytest.raises(RuntimeError, match='超时'):
            probe_video_end(recording, 14, timeout=.05)
    assert time.monotonic() - start < 3
    assert processes[0].poll() is not None


def test_adjusted_recording_completes_but_never_schedules_original_deletion(recording, tmp_path):
    store = Store(tmp_path / 'data/personcut.db')
    store.set_settings(store.settings() | {'delete_originals': True, 'auto_scan': False})
    source = store.save_source(dict(name='测试', camera='00', path=str(tmp_path),
                                    output_path=str(tmp_path / 'out'), enabled=True, recursive=False))
    stat = recording.stat()
    file = store.observe_file(source['id'], recording.name, str(recording), stat.st_size, stat.st_mtime_ns, 0)
    runtime = Runtime(Config(data=tmp_path / 'data', storage_root=tmp_path, workers=False), store)
    runtime.analyzer = analyzer()
    store.enqueue(file['id'])
    task = store.claim_task()
    runtime.process(task)
    completed = store.get_task(task['id'])
    assert completed['status'] == 'completed', completed['error']
    assert completed['analysis']['timeline']['video_seconds'] == pytest.approx(4)
    assert store.get_file(file['id'])['duration'] == pytest.approx(4)
    clips = store.list_clips()['items']
    assert len(clips) == 1
    assert clips[0]['duration'] == pytest.approx(4, abs=.15)
    assert store.stats()['cleanup']['pending'] == 0
    runtime.cleanup_originals(now=10**12)
    assert recording.exists()
    assert any('保留原片' in event['message'] for event in store.events())
