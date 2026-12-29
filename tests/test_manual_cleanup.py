"""Manual cleanup freezes a reviewed batch and never authorizes unrelated recordings."""

import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from personcut.app import create_app
from personcut.audio import AudioAnalyzer
from personcut.config import Config
from personcut.media import export_record_path
from personcut.store import Store
from personcut.worker import Runtime


@pytest.fixture
def setup(tmp_path):
    recordings = tmp_path / 'camera'
    recordings.mkdir()
    config = Config(data=tmp_path / 'data', storage_root=tmp_path, workers=False)
    app = create_app(config)
    store, runtime = app.state.store, app.state.runtime
    store.set_settings(store.settings() | {'auto_scan': False, 'delete_originals': False})
    source = store.save_source(dict(name='卧室摄像头', camera='卧室', path=str(recordings),
                                    output_path=str(tmp_path / 'out'), enabled=True, recursive=False,
                                    rules={'delete_originals': False}))

    def make(name, *, completed=True, hits=True, audio=False):
        path = recordings / name
        command = ['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=size=160x90:rate=10']
        if audio:
            command += ['-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000', '-c:a', 'aac']
        subprocess.run(command + ['-t', '4', '-c:v', 'libx264', str(path)], check=True)
        old = time.time() - 600
        os.utime(path, (old, old))
        stat = path.stat()
        file = store.observe_file(source['id'], name, str(path), stat.st_size, stat.st_mtime_ns, 0)
        if completed:
            runtime.analyzer = SimpleNamespace(analyze=lambda *args, **kwargs: dict(
                frames=4, reviewed_frames=4, target_frames=2 if hits else 0,
                target_times={'person': [1, 2] if hits else []}, segments=[(0, 4)] if hits else []))
            store.enqueue(file['id'])
            task = store.claim_task()
            runtime.process(task)
            assert store.get_task(task['id'])['status'] == 'completed'
        return store.get_file(file['id']), path

    with TestClient(app) as client:
        yield client, store, runtime, source, make


def preview(client):
    response = client.post('/api/original-cleanup/preview', json={})
    assert response.status_code == 200, response.text
    return response.json()


def confirm(client, batch, ids):
    return client.post(f"/api/original-cleanup/{batch['id']}/confirm",
                       json={'file_ids': ids, 'confirm_delete_originals': True})


def clean(runtime, count=1):
    for _ in range(count):
        runtime.cleanup_originals(now=time.time() + 10)


def test_manual_batch_reuses_clips_with_automatic_cleanup_disabled(setup):
    client, store, runtime, _, make = setup
    file, path = make('first.mp4')
    _, fresh = make('new.mp4', completed=False)
    clip = store.list_clips()['items'][0]
    output = Path(clip['output_root']) / clip['path']
    original_clip = output.read_bytes()
    batch = preview(client)
    assert [item['file_id'] for item in batch['items']] == [file['id']]
    assert batch['total_bytes'] == file['size']
    assert batch['items'][0]['clip_count'] == 1
    assert confirm(client, batch, [file['id']]).status_code == 200
    runtime.analyzer = SimpleNamespace(analyze=lambda *a, **k: pytest.fail('manual cleanup must not run inference'))
    clean(runtime)
    assert not path.exists()
    assert fresh.exists()
    assert output.read_bytes() == original_clip
    assert not store.settings()['delete_originals']
    assert store.stats()['cleanup']['deleted'] == 1
    assert store.list_files(query='first.mp4')['items'][0]['cleanup_status'] == 'deleted'
    result = client.get(f"/api/original-cleanup/{batch['id']}").json()
    assert result['state'] == 'completed' and result['deleted'] == 1


def test_recordings_completed_after_preview_cannot_join_the_batch(setup):
    client, _, runtime, _, make = setup
    first, original = make('first.mp4')
    batch = preview(client)
    added, fresh = make('new.mp4')
    assert confirm(client, batch, [added['id']]).status_code == 422
    assert confirm(client, batch, [first['id']]).status_code == 200
    clean(runtime, 2)
    assert not original.exists() and fresh.exists()


@pytest.mark.parametrize('ack', [None, False, 'true', 1])
def test_confirmation_requires_an_explicit_boolean_acknowledgement(setup, ack):
    client, _, runtime, _, make = setup
    file, path = make('first.mp4')
    batch = preview(client)
    body = {'file_ids': [file['id']]}
    if ack is not None:
        body['confirm_delete_originals'] = ack
    response = client.post(f"/api/original-cleanup/{batch['id']}/confirm", json=body)
    assert response.status_code == 422
    clean(runtime)
    assert path.exists()


def test_only_the_reviewed_selection_is_cleaned(setup):
    client, _, runtime, _, make = setup
    first, original = make('first.mp4')
    _, kept = make('second.mp4')
    batch = preview(client)
    assert confirm(client, batch, [first['id']]).status_code == 200
    clean(runtime, 2)
    assert not original.exists() and kept.exists()


def test_same_name_replacement_after_preview_is_preserved(setup):
    client, _, runtime, _, make = setup
    file, path = make('first.mp4')
    batch = preview(client)
    stat = path.stat()
    replacement = path.with_suffix('.replacement')
    replacement.write_bytes(b'x' * stat.st_size)
    os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    os.replace(replacement, path)
    assert confirm(client, batch, [file['id']]).status_code == 200
    clean(runtime)
    assert path.read_bytes() == b'x' * stat.st_size
    result = client.get(f"/api/original-cleanup/{batch['id']}").json()
    assert result['blocked'] == 1 and result['deleted'] == 0


@pytest.mark.parametrize('damage', ['clip', 'manifest'])
def test_damaged_exports_keep_the_original(setup, damage):
    client, store, runtime, _, make = setup
    file, path = make('first.mp4')
    batch = preview(client)
    clip = store.list_clips()['items'][0]
    output = Path(clip['output_root']) / clip['path']
    if damage == 'clip':
        output.write_bytes(b'broken')
    else:
        export_record_path(runtime.config.data, output).unlink()
    assert confirm(client, batch, [file['id']]).status_code == 200
    clean(runtime)
    assert path.exists()
    result = client.get(f"/api/original-cleanup/{batch['id']}").json()
    assert result['blocked'] == 1 and result['items'][0]['error']


def test_changed_database_version_invalidates_confirmation(setup):
    client, store, runtime, source, make = setup
    file, path = make('first.mp4')
    batch = preview(client)
    with path.open('ab') as stream:
        stream.write(b'new video bytes')
    stat = path.stat()
    store.observe_file(source['id'], path.name, str(path), stat.st_size, stat.st_mtime_ns, time.time())
    assert confirm(client, batch, [file['id']]).status_code == 422
    clean(runtime)
    assert path.exists()


def test_cancelled_batch_never_deletes_pending_originals(setup):
    client, _, runtime, _, make = setup
    file, path = make('first.mp4')
    batch = preview(client)
    assert confirm(client, batch, [file['id']]).status_code == 200
    assert client.post(f"/api/original-cleanup/{batch['id']}/cancel", json={}).status_code == 200
    clean(runtime)
    assert path.exists()
    assert client.get(f"/api/original-cleanup/{batch['id']}").json()['state'] == 'cancelled'


def test_empty_target_recording_is_explicit_in_preview_and_can_be_cleaned(setup):
    client, _, runtime, _, make = setup
    file, path = make('empty.mp4', hits=False)
    batch = preview(client)
    assert batch['items'][0]['clip_count'] == 0
    assert batch['items'][0]['no_targets'] is True
    assert confirm(client, batch, [file['id']]).status_code == 200
    clean(runtime)
    assert not path.exists()


@pytest.mark.parametrize('issue', ['adjusted_timeline', 'missing_analysis', 'failed'])
def test_unsafe_or_incomplete_processing_is_excluded_from_preview(setup, issue):
    client, store, _, _, make = setup
    file, _ = make('first.mp4')
    task = store.list_tasks()['items'][0]
    if issue == 'adjusted_timeline':
        store.update_task(task['id'], analysis=task['analysis'] | {'timeline': {'status': 'adjusted'}})
    elif issue == 'missing_analysis':
        store.update_task(task['id'], analysis={})
    else:
        with store.db() as db:
            db.execute("update tasks set status='failed' where id=?", (task['id'],))
    batch = preview(client)
    assert batch['items'] == []
    assert any(item['file_id'] == file['id'] and item['reason'] for item in batch['skipped'])


def test_confirmed_queue_survives_a_runtime_restart(setup):
    client, store, runtime, _, make = setup
    file, path = make('first.mp4')
    batch = preview(client)
    assert confirm(client, batch, [file['id']]).status_code == 200
    restarted = Runtime(runtime.config, Store(store.path))
    clean(restarted)
    assert not path.exists()


def test_cancelling_during_capture_restores_original_and_finishes_batch(setup):
    client, _, runtime, _, make = setup
    file, path = make('first.mp4')
    data = path.read_bytes()
    batch = preview(client)
    assert confirm(client, batch, [file['id']]).status_code == 200
    rename = os.rename

    def cancel_after_capture(*args, **kwargs):
        rename(*args, **kwargs)
        runtime.store.cancel_manual_cleanup(batch['id'])

    with patch('personcut.cleanup.os.rename', side_effect=cancel_after_capture):
        clean(runtime)
    assert path.read_bytes() == data
    assert not list(path.parent.glob('.personcut-cleanup-*'))
    result = client.get(f"/api/original-cleanup/{batch['id']}").json()
    assert result['state'] == 'cancelled' and result['pending'] == 0
    assert result['items'][0]['status'] == 'kept'


def test_cancel_during_capture_never_overwrites_a_new_camera_file(setup):
    client, _, runtime, _, make = setup
    file, path = make('first.mp4')
    data = path.read_bytes()
    batch = preview(client)
    assert confirm(client, batch, [file['id']]).status_code == 200
    rename = os.rename

    def replace_then_cancel(*args, **kwargs):
        rename(*args, **kwargs)
        path.write_bytes(b'new camera generation')
        runtime.store.cancel_manual_cleanup(batch['id'])

    with patch('personcut.cleanup.os.rename', side_effect=replace_then_cancel):
        clean(runtime)
    assert path.read_bytes() == b'new camera generation'
    captured = list(path.parent.glob('.personcut-cleanup-*'))
    assert len(captured) == 1 and captured[0].read_bytes() == data
    result = client.get(f"/api/original-cleanup/{batch['id']}").json()
    assert result['blocked'] == 1 and result['items'][0]['error']


def test_one_damaged_clip_does_not_prevent_other_selected_originals_being_cleaned(setup):
    client, store, runtime, _, make = setup
    first, damaged = make('first.mp4')
    second, healthy = make('second.mp4')
    batch = preview(client)
    clip = next(c for c in store.list_clips()['items'] if c['file_id'] == first['id'])
    (Path(clip['output_root']) / clip['path']).write_bytes(b'broken')
    assert confirm(client, batch, [first['id'], second['id']]).status_code == 200
    clean(runtime, 2)
    assert damaged.exists() and not healthy.exists()
    result = client.get(f"/api/original-cleanup/{batch['id']}").json()
    assert result['state'] == 'completed' and result['deleted'] == 1 and result['blocked'] == 1


@pytest.mark.parametrize('invalid', ['cancelled', 'expired', 'confirmed'])
def test_invalid_preview_cannot_be_confirmed_or_confirmed_twice(setup, invalid):
    client, store, _, _, make = setup
    file, _ = make('first.mp4')
    batch = preview(client)
    if invalid == 'cancelled':
        assert client.post(f"/api/original-cleanup/{batch['id']}/cancel", json={}).status_code == 200
    elif invalid == 'expired':
        with store.db() as db:
            db.execute('UPDATE manual_cleanup_batches SET expires_at=0 WHERE id=?', (batch['id'],))
    else:
        assert confirm(client, batch, [file['id']]).status_code == 200
    assert confirm(client, batch, [file['id']]).status_code == 422
    with store.db() as db:
        assert db.execute('SELECT COUNT(*) FROM manual_cleanup_jobs').fetchone()[0] == (invalid == 'confirmed')


def test_preview_limit_does_not_get_stuck_on_already_deleted_recordings(setup):
    client, store, _, source, make = setup
    for i in range(2001):
        file = store.observe_file(source['id'], f'000-old-{i}.mp4', source['path'] + f'/000-old-{i}.mp4',
                                  10, 0, 0)
        with store.db() as db:
            db.execute('UPDATE files SET missing=1 WHERE id=?', (file['id'],))
    file, _ = make('new-completed.mp4')
    batch = preview(client)
    assert [item['file_id'] for item in batch['items']] == [file['id']]
    assert batch['truncated'] is False


@pytest.mark.parametrize('targets', [['baby_cry'], ['person', 'baby_cry']])
@pytest.mark.parametrize('kind', ['manual', 'automatic'])
def test_completed_audio_detection_can_be_cleaned_without_visual_frame_requirements(setup, targets, kind):
    client, store, runtime, source, make = setup
    automatic = kind == 'automatic'
    store.set_settings(store.settings() | {'delete_originals': automatic})
    store.save_source(source | {'targets': targets, 'rules': {'delete_originals': automatic}}, source['id'])
    runtime.audio_analyzer = AudioAnalyzer(runtime.config.model_dir)
    # Keep audio decode, event construction and exports real; replace external model prediction only.
    runtime.audio_analyzer.model = SimpleNamespace(samples=15600, score=lambda _: .95)
    file, path = make('with-audio.mp4', audio=True)
    task = store.list_tasks()['items'][0]
    assert task['analysis']['audio']['status'] == 'completed'
    assert task['analysis']['audio']['events']
    if not automatic:
        batch = preview(client)
        assert batch['items'][0]['no_targets'] is False
        assert confirm(client, batch, [file['id']]).status_code == 200
    runtime.cleanup_originals(now=time.time() + 3700)
    assert not path.exists()
    assert store.stats()['cleanup']['deleted'] == 1


def test_skipped_audio_analysis_keeps_original_out_of_manual_cleanup(setup):
    client, store, _, source, make = setup
    store.save_source(source | {'targets': ['person', 'baby_cry']}, source['id'])
    file, path = make('no-audio.mp4')
    batch = preview(client)
    assert not batch['items']
    assert any(item['file_id'] == file['id'] for item in batch['skipped'])
    assert path.exists()


def test_manual_routes_require_login_and_reject_cross_origin_deletion_requests(tmp_path):
    app = create_app(Config(data=tmp_path / 'data', storage_root=tmp_path, workers=False,
                            password='isolated-test-password'))
    with TestClient(app) as client:
        assert client.post('/api/original-cleanup/preview', json={}).status_code == 401
        assert client.post('/api/login', json={'password': 'isolated-test-password'}).status_code == 200
        batch = preview(client)
        response = client.post(f"/api/original-cleanup/{batch['id']}/confirm",
                               headers={'Origin': 'https://untrusted.example'},
                               json={'file_ids': ['unknown'], 'confirm_delete_originals': True})
        assert response.status_code == 403
