#!/usr/bin/env python3
"""Prepare research exports from an external, pinned EfficientAT checkout.

Requires torch 2.9.1, torchaudio 2.9.1, torchvision 0.24.1 and onnx 1.20.0.
These dependencies and the exported models are not part of the production image.
"""
import argparse
import contextlib
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np
import torch
import torchaudio

CHECKPOINTS = {
    'mn10_as': ('mn10_as_mAP_471.pt', 1, '0bd7dc2443af498c289a2e739f02ebb515d6aa3fd3ab9db539c86123ae368a4e'),
    'dymn10_as': ('dymn10_as.pt', 1, 'f363baafb6f9dd807c55a60254565ff94373ea0964f08730ea8cf23d1865725d'),
    'dymn20_as': ('dymn20_as_mAP_493.pt', 2, 'bd95c4cd78bbb7281999d36a9d296a687dc7be3aa533df1e8beedd2f274c6324'),
}


class Scores(torch.nn.Module):
    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, spec):
        return torch.sigmoid(self.model(spec)[0].float())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--fixtures', type=Path, required=True)
    parser.add_argument('--models', nargs='+', choices=CHECKPOINTS, default=list(CHECKPOINTS))
    parser.add_argument('--seconds', type=int, choices=(1, 2, 5), default=5)
    args = parser.parse_args()
    source, output, fixtures = args.source.resolve(), args.output.resolve(), args.fixtures.resolve()
    output.mkdir(parents=True, exist_ok=True)
    os.chdir(source)
    sys.path.insert(0, str(source))
    from models.dymn.model import get_model as get_dymn
    from models.mn.model import get_model as get_mn
    from models.preprocess import AugmentMelSTFT

    torch.set_num_threads(1)
    torch.manual_seed(29)
    labels = list(csv.DictReader((source / 'metadata/class_labels_indices.csv').open()))
    cry = next(row for row in labels if row['display_name'] == 'Baby cry, infant cry')
    (output / 'cry-class.json').write_text(json.dumps(cry))
    mel = AugmentMelSTFT(freqm=0, timem=0).eval()
    basis, _ = torchaudio.compliance.kaldi.get_mel_banks(128, 1024, 32000, 0, 15000,
                                                      vtln_low=100, vtln_high=-500, vtln_warp_factor=1)
    np.save(output / 'mel-basis.npy', torch.nn.functional.pad(basis, (0, 1)).numpy())
    np.save(output / 'hann.npy', mel.window.numpy())
    references, real = [], []
    with torch.no_grad():
        for seconds in (1, 2, 5):
            wave = torch.randn(1, seconds * 32000) * .03
            spec = mel(wave).unsqueeze(1)
            np.save(output / f'wave-{seconds}.npy', wave.numpy()[0])
            np.save(output / f'spec-{seconds}.npy', spec.numpy())
            references.append((seconds, spec))
        for key, file in [('cry', '2-80482-A-20.wav'), ('rain', '1-17367-A-10.wav'),
                          ('speech', 'speech-clean.wav'), ('silence', None)]:
            wave = np.fromfile(fixtures / (file + '.f32'), dtype='<f4') if file else np.zeros(160000, np.float32)
            wave = np.pad(wave[:160000], (0, max(0, 160000 - len(wave))))
            spec = mel(torch.from_numpy(wave[None]))[:, None]
            np.save(output / f'real-wave-{key}.npy', wave)
            np.save(output / f'real-spec-{key}.npy', spec.numpy())
            real.append((key, spec))
    metadata = []
    for name in args.models:
        file, width, sha = CHECKPOINTS[name]
        checkpoint = source / 'resources' / file
        if hashlib.sha256(checkpoint.read_bytes()).hexdigest() != sha:
            raise RuntimeError(f'Official checkpoint checksum mismatch: {name}')
        with (output / 'construction.log').open('a') as log, contextlib.redirect_stdout(log):
            model = (get_dymn if name.startswith('dymn') else get_mn)(width_mult=width).eval()
        model.load_state_dict(torch.load(checkpoint, map_location='cpu', weights_only=True), strict=True)
        wrapped = Scores(model).eval()
        with torch.no_grad():
            for seconds, spec in references:
                np.save(output / f'{name}-score-{seconds}.npy', wrapped(spec).numpy())
            for key, spec in real:
                np.save(output / f'{name}-real-score-{key}.npy', wrapped(spec).numpy())
            example = next(spec for seconds, spec in references if seconds == args.seconds)
            axes = None if name.startswith('dymn') else {'spec': {3: 'frames'}}
            torch.onnx.export(wrapped, example, output / f'{name}.onnx', input_names=['spec'],
                              output_names=['scores'], dynamic_axes=axes, opset_version=17,
                              dynamo=False, external_data=False)
        row = dict(name=name, parameters=sum(p.numel() for p in model.parameters()),
                   checkpoint_bytes=checkpoint.stat().st_size, checkpoint_sha256=sha,
                   onnx_bytes=(output / f'{name}.onnx').stat().st_size,
                   onnx_sha256=hashlib.sha256((output / f'{name}.onnx').read_bytes()).hexdigest(),
                   export_window_seconds=args.seconds)
        metadata.append(row)
        (output / 'manifest.json').write_text(json.dumps(metadata, indent=2))
        print(json.dumps(row), flush=True)


if __name__ == '__main__':
    main()
