#!/usr/bin/env python3
"""قياس جودة التحويل: دقة الطبقة (بـ RMVPE)، الأوكتافات، والنشاز.
python tools/evaluate.py original_lead.wav converted_lead.wav [pitch_shift]"""
import sys
from pathlib import Path
import numpy as np
import librosa


def rmvpe_f0(path, model):
    y, _ = librosa.load(str(path), sr=16000, mono=True)
    return model.infer_from_audio(y.astype(np.float32), thred=0.03)


def main():
    import rvc_python
    from rvc_python.lib.rmvpe import RMVPE
    lib = Path(rvc_python.__file__).parent
    model = RMVPE(str(lib / "base_model" / "rmvpe.pt"), is_half=False, device="cpu")
    shift = float(sys.argv[3]) if len(sys.argv) > 3 else 0
    f1 = rmvpe_f0(sys.argv[1], model) * 2 ** (shift / 12)
    f2 = rmvpe_f0(sys.argv[2], model)
    n = min(len(f1), len(f2))
    f1, f2 = f1[:n], f2[:n]
    v1, v2 = f1 > 0, f2 > 0
    m = v1 & v2
    c = 1200 * np.log2(f2[m] / f1[m])
    ok = np.abs(c) < 50
    octv = np.abs(np.abs(c) - 1200) < 100
    print(f"frames voiced (orig/conv/both): {v1.sum()}/{v2.sum()}/{m.sum()}")
    print(f"in tune <50c : {100*ok.mean():5.1f}%")
    print(f"octave errors: {100*octv.mean():5.1f}%")
    print(f"off-key other: {100*(~ok & ~octv).mean():5.1f}%")
    print(f"median |cents| (in-tune frames): {np.median(np.abs(c[ok])):.1f}")
    print(f"voicing lost  : {100*(v1 & ~v2).sum()/max(v1.sum(),1):5.1f}%  (original sung, converted silent)")
    print(f"voicing extra : {100*(~v1 & v2).sum()/max(v1.sum(),1):5.1f}%  (converted buzzing where original silent)")




def artifacts(orig_path, conv_path):
    """طنين بالسكوت + حدّة الـ س/ش مقارنة بالأصل."""
    import soundfile as sf
    from scipy.signal import butter, sosfiltfilt
    o, sr = librosa.load(str(orig_path), sr=44100, mono=True)
    c, _ = librosa.load(str(conv_path), sr=44100, mono=True)
    n = min(len(o), len(c)); o, c = o[:n], c[:n]
    hop = 512
    ro = librosa.feature.rms(y=o, hop_length=hop)[0]; rc = librosa.feature.rms(y=c, hop_length=hop)[0]
    sil = 20 * np.log10(ro + 1e-9) < 20 * np.log10(ro.max()) - 45
    noise = 20 * np.log10(np.sqrt((rc[sil] ** 2).mean()) + 1e-9) - 20 * np.log10(rc.max())
    sos = butter(4, 5500, "hp", fs=sr, output="sos")
    def hf_ratio(x):
        return 10 * np.log10((sosfiltfilt(sos, x) ** 2).sum() / (x ** 2).sum())
    return noise, hf_ratio(o), hf_ratio(c)


if __name__ == "__main__":
    main()
    nz, ho, hc = artifacts(sys.argv[1], sys.argv[2])
    print(f"noise in silences: {nz:6.1f} dB (re peak; lower = cleaner)")
    print(f"sibilance (>5.5k): original {ho:5.1f} dB | converted {hc:5.1f} dB (closer = more natural)")
