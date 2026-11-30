#!/usr/bin/env python3
"""
voice_swap.py - تحويل صوت المغني في أغنية إلى صوت موديل RVC (.pth) يوفّره المستخدم.

المراحل:
  1. فصل الفوكال عن الموسيقى (BS-RoFormer)            -> vocals.wav / instrumental.wav
  2. فصل الكورال / الباك فوكال عن الصوت الرئيسي        -> lead.wav / backing.wav
  3. إزالة الصدى من الصوت الرئيسي (اختياري)            -> lead_dry.wav
  4. تحويل الصوت بـ RVC مع RMVPE (بدون تصحيح للسلّم الغربي، يحافظ على ربع التون والعُرَب)
  5. ميكساج: EQ + كومبرسور + ريفيرب + دمج مع الموسيقى + توحيد الـ loudness
  6. علامة AI: صوت قصير بالبداية (اختياري) + بيانات وصفية داخل الملف

الاستخدام:
  python voice_swap.py song.mp3 --model voice.pth --index voice.index --out result
"""
import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

SR = 44100
VOCAL_MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"      # فصل فوكال/موسيقى
KARAOKE_MODEL = "mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956.ckpt"  # رئيسي/كورال
DEREVERB_MODEL = "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt"       # إزالة صدى


def log(msg):
    print(f"[voice-swap] {msg}", flush=True)


# ---------------------------------------------------------------- separation
def separate(path: Path, model: str, workdir: Path) -> dict:
    """يرجّع dict: اسم المسار (vocals/instrumental/...) -> ملف."""
    # كاش: إذا الفصل معمول قبل لنفس الملف بنفس الموديل، ما نعيده
    mtag = Path(model).stem
    outs = [o for o in workdir.glob("*.wav")
            if o.name.startswith(path.stem + "_(")
            and o.stem.count("(") == path.stem.count("(") + 1
            and mtag[:20] in o.stem]
    if len(outs) < 2:
        from audio_separator.separator import Separator
        sep = Separator(output_dir=str(workdir), output_format="WAV",
                        sample_rate=SR)
        sep.load_model(model_filename=model)
        outs = [workdir / Path(o).name for o in sep.separate(str(path))]
    stems = {}
    for o in outs:
        # الاسم بيحمل وسوم كل المراحل السابقة، مثلاً song_(Vocals)_..._(Instrumental)_...
        # الوسم الأخير هو اللي بيوصف هالملف
        tags = re.findall(r"\(([^)]+)\)", o.stem.lower())
        if tags:
            stems[tags[-1]] = o
    log(f"{model}: {', '.join(stems)}")
    return stems


# ---------------------------------------------------------------- conversion
def load_rvc(a, models_dir: Path):
    from rvc_python.infer import RVCInference

    device = a.device or ("cuda:0" if _has_cuda() else "cpu")
    log(f"RVC على {device}")
    # rvc-python بيقرأ الموديلات من مجلد: <models_dir>/<name>/{*.pth,*.index}
    mdir = models_dir / "voice"
    shutil.rmtree(mdir, ignore_errors=True)
    mdir.mkdir(parents=True)
    shutil.copy(a.model, mdir / "model.pth")
    if a.index:
        shutil.copy(a.index, mdir / "model.index")
    rvc = RVCInference(models_dir=str(models_dir), device=device)
    rvc.load_model("voice", version=_model_version(a.model))
    _patch_f0()
    rvc._index = str(mdir / "model.index") if a.index else ""
    return rvc


def convert(rvc, src: Path, out: Path, a, pitch=None):
    import scipy.io.wavfile as wavfile
    res = rvc.vc.vc_single(
        sid=0, input_audio_path=str(src),
        f0_up_key=a.pitch if pitch is None else pitch, f0_method=a.f0,
        file_index=rvc._index, index_rate=a.index_rate, filter_radius=3,
        resample_sr=0, rms_mix_rate=0.25, protect=a.protect,
        f0_file="", file_index2="")
    # rvc-python بيرجّع نص الخطأ بدل ما يوقف، فلازم نفحص
    if not isinstance(res, np.ndarray):
        sys.exit(f"فشل تحويل الصوت: {res}")
    wavfile.write(str(out), rvc.vc.tgt_sr, res)


# ---------------------------------------------------------------- pitch cleanup
def clean_f0(f0, fps=100):
    """تصليح منحنى الطبقة قبل التحويل، بدون ما نمسح العُرَب والفيبراتو:
    - تصليح القفزات الغلط بأوكتاف كامل (خطأ شائع بالطبقات العالية والعُرَب)
    - تعبئة فجوات صغيرة جوّا النغمة (بتعمل طقطقة)
    - حذف جزر صوت قصيرة جداً (بتعمل طنين)"""
    f0 = f0.astype(np.float64).copy()
    v = f0 > 0
    if v.sum() < 10:
        return f0
    lf = np.where(v, np.log2(np.maximum(f0, 1e-6)), np.nan)
    # 1) octave fix against a ~0.3s running median of voiced frames
    w = int(0.15 * fps)
    for i in np.flatnonzero(v):
        seg = lf[max(0, i - w): i + w + 1]
        med = np.nanmedian(seg)
        d = lf[i] - med
        if abs(abs(d) - 1) < 0.2:          # بعيد أوكتاف تقريباً عن محيطه
            lf[i] -= np.sign(d)
    f0 = np.where(v, 2 ** lf, 0.0)
    # 2) fill short unvoiced gaps (< 40ms) between voiced frames
    gap = int(0.04 * fps)
    idx = np.flatnonzero(v)
    for a_, b_ in zip(idx[:-1], idx[1:]):
        if 1 < b_ - a_ <= gap + 1:
            f0[a_ + 1:b_] = np.exp(np.linspace(np.log(f0[a_]), np.log(f0[b_]), b_ - a_ + 1)[1:-1])
    # 3) remove voiced islands shorter than 30ms
    v = f0 > 0
    isl = int(0.03 * fps)
    i = 0
    n = len(v)
    while i < n:
        if v[i]:
            j = i
            while j < n and v[j]:
                j += 1
            if j - i < isl:
                f0[i:j] = 0
            i = j
        else:
            i += 1
    return f0


def _patch_f0():
    from rvc_python.modules.vc import pipeline as pl
    if getattr(pl.Pipeline, "_vs_patched", False):
        return
    orig = pl.Pipeline.get_f0

    def get_f0(self, *args, **kw):
        _, f0bak = orig(self, *args, **kw)
        f0 = clean_f0(f0bak, fps=self.sr // self.window)
        mn, mx = 1127 * np.log(1 + 50 / 700), 1127 * np.log(1 + 1100 / 700)
        mel = 1127 * np.log(1 + f0 / 700)
        mel[mel > 0] = (mel[mel > 0] - mn) * 254 / (mx - mn) + 1
        mel = np.clip(mel, 1, 255)
        return np.rint(mel).astype(np.int32), f0.astype(np.float32)

    pl.Pipeline.get_f0 = get_f0
    pl.Pipeline._vs_patched = True


# ---------------------------------------------------------------- vocal cleanup
def gate_like(conv, ref, quiet_db=-30, hop=256):
    """RVC أحياناً بيعمل طنين أو نَفَس معدني بالفراغات بين الكلمات وبالسكوت.
    بالأماكن الهادية بالأصل، الصوت المحوّل ممنوع يكون أعلى من الأصلي:
    بيتبع علو المغني الأصلي لحظة بلحظة (نهايات الكلمات والنَّفَس بيضلّوا)."""
    import librosa
    def env(x):
        return librosa.feature.rms(y=x.mean(0), frame_length=1024, hop_length=hop)[0] + 1e-9
    er, ec = env(ref), env(conv)
    n = min(len(er), len(ec))
    er, ec = er[:n], ec[:n]
    quiet = 20 * np.log10(er) < 20 * np.log10(er.max()) + quiet_db
    g = np.ones(n)
    g[quiet] = np.minimum(1.0, er[quiet] / ec[quiet])
    k = np.hanning(max(3, int(0.02 * SR / hop)))           # 20ms smoothing
    g = np.convolve(g, k / k.sum(), "same")
    gs = np.interp(np.arange(conv.shape[1]), np.arange(n) * hop + hop // 2, g)
    return (conv * gs[None, :]).astype(np.float32)


def deess(y, freq=5500, thresh_db=-28, max_cut_db=8):
    """تخفيف الـ "س" و"ش" الحادة، وهي من أوضح علامات الصوت المصنوع."""
    from scipy.signal import butter, sosfiltfilt
    sos = butter(4, freq, "hp", fs=SR, output="sos")
    hi = sosfiltfilt(sos, y, axis=1)
    lo = y - hi
    hop = 256
    e = np.sqrt(np.convolve((hi.mean(0)) ** 2, np.ones(hop) / hop, "same") + 1e-12)
    edb = 20 * np.log10(e)
    over = np.clip(edb - thresh_db, 0, max_cut_db)
    gain = 10 ** (-over / 20)
    return (lo + hi * gain[None, :]).astype(np.float32)


def match_tone(conv, ref, max_db=4.0):
    """بيقرّب توازن الترددات للصوت المحوّل من تسجيل الأغنية الأصلي
    (المايك والغرفة والإنتاج) عشان يقعد بالميكس طبيعي. التغيير ناعم ومحدود."""
    import librosa
    n_fft = 4096
    def spec(x):
        S = np.abs(librosa.stft(x.mean(0), n_fft=n_fft, hop_length=1024))
        loud = S.sum(0) > np.percentile(S.sum(0), 40)
        return S[:, loud].mean(1) + 1e-9
    d = 20 * np.log10(spec(ref) / spec(conv))
    d -= np.median(d[(np.arange(len(d)) > 20) & (np.arange(len(d)) < 900)])
    # smooth ~1/3 octave
    freqs = np.linspace(0, SR / 2, len(d))
    sm = np.empty_like(d)
    for i, f in enumerate(freqs):
        lo_, hi_ = f / 1.12, f * 1.12
        m = (freqs >= lo_) & (freqs <= hi_)
        sm[i] = d[m].mean() if m.any() else d[i]
    sm = np.clip(sm, -max_db, max_db)
    sm[freqs < 80] = 0
    g = 10 ** (sm / 20)
    out = []
    for ch in conv:
        S = librosa.stft(ch, n_fft=n_fft, hop_length=1024)
        out.append(librosa.istft(S * g[:, None], hop_length=1024, length=len(ch)))
    return np.stack(out).astype(np.float32)


def estimate_reverb(dry: Path, reverb_only: Path, default):
    """بيقدّر كمية الصدى بالأغنية الأصلية: نسبة طاقة الصدى لحاله للصوت الجاف."""
    try:
        d, w = load(dry), load(reverb_only)
        ratio = np.sqrt((w ** 2).mean() / max((d ** 2).mean(), 1e-12))
        return float(np.clip(ratio * 1.5, 0.02, 0.35))
    except Exception:
        return default


def _model_version(pth):
    """يعرف إذا الموديل RVC v1 أو v2 من محتواه."""
    try:
        import torch
        ckpt = torch.load(pth, map_location="cpu")
        return ckpt.get("version", "v1") if isinstance(ckpt, dict) else "v2"
    except Exception:
        return "v2"


def _has_cuda():
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


# ---------------------------------------------------------------- mixing
def load(path, sr=SR):
    import librosa
    y, _ = librosa.load(str(path), sr=sr, mono=False)
    if y.ndim == 1:
        y = np.stack([y, y])
    return y.astype(np.float32)


def match_len(*arrs):
    n = max(x.shape[1] for x in arrs)
    return [np.pad(x, ((0, 0), (0, n - x.shape[1]))) for x in arrs]


def process_vocal(y, reverb_amount):
    from pedalboard import (Pedalboard, HighpassFilter, PeakFilter,
                            HighShelfFilter, Compressor, Reverb, Limiter)
    board = Pedalboard([
        HighpassFilter(cutoff_frequency_hz=90),
        PeakFilter(cutoff_frequency_hz=300, gain_db=-2.0, q=1.0),   # تقليل الطين
        PeakFilter(cutoff_frequency_hz=3000, gain_db=1.5, q=0.8),   # وضوح
        HighShelfFilter(cutoff_frequency_hz=10000, gain_db=1.5),    # هوا
        Compressor(threshold_db=-18, ratio=3, attack_ms=5, release_ms=80),
        Reverb(room_size=0.35, damping=0.5, wet_level=reverb_amount,
               dry_level=1.0, width=0.9),
        Limiter(threshold_db=-1.0),
    ])
    return board(y, SR)


def normalize_lufs(y, target=-14.0):
    import pyloudnorm as pyln
    meter = pyln.Meter(SR)
    loud = meter.integrated_loudness(y.T)
    if np.isfinite(loud):
        y = pyln.normalize.loudness(y.T, loud, target).T
    peak = np.max(np.abs(y))
    return y / peak * 0.98 if peak > 0.98 else y


def mix(vocal, instrumental, backing, a, out_wav: Path):
    v = process_vocal(load(vocal), a.reverb)
    # نفس مستوى الصوت الأصلي بالنسبة للموسيقى
    if getattr(a, "_ref_rms", None):
        v *= a._ref_rms / max(np.sqrt((v ** 2).mean()), 1e-9)
    inst = load(instrumental)
    parts = [v * a.vocal_gain, inst]
    if backing is not None:
        parts.append(load(backing) * a.backing_gain)
    parts = match_len(*parts)
    y = sum(parts)

    if a.tag_audio:
        tag = load(a.tag_audio)
        gap = np.zeros((2, int(0.4 * SR)), dtype=np.float32)
        y = np.concatenate([tag, gap, y], axis=1)

    y = normalize_lufs(y, a.lufs)
    sf.write(out_wav, y.T, SR, subtype="PCM_24")


def export_mp3(wav: Path, mp3: Path, label: str):
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(wav),
        "-codec:a", "libmp3lame", "-b:a", "320k",
        "-metadata", f"comment={label}",
        "-metadata", f"description={label}",
        "-metadata", "AI_GENERATED=true",
        str(mp3)], check=True)


# ---------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(description="تحويل صوت المغني بموديل RVC")
    p.add_argument("song")
    p.add_argument("--model", required=True, help="ملف موديل RVC (.pth)")
    p.add_argument("--index", help="ملف .index للموديل (يحسّن التشابه)")
    p.add_argument("--out", default="output", help="مجلد النتائج")
    p.add_argument("--pitch", type=int, default=0, help="نقل الطبقة بالنصف تون")
    p.add_argument("--f0", default="rmvpe", choices=["rmvpe", "crepe", "harvest", "pm"])
    p.add_argument("--index-rate", type=float, default=0.6)
    p.add_argument("--protect", type=float, default=0.33)
    p.add_argument("--no-backing", action="store_true",
                   help="ما تفصل الكورال (أسرع، بس الكورال بيتحوّل مع الصوت)")
    p.add_argument("--no-dereverb", action="store_true")
    p.add_argument("--reverb", type=float, default=None,
                   help="كمية الريفيرب 0-1 (بدونها بيقدّرها من الأغنية الأصلية)")
    p.add_argument("--keep-backing", dest="convert_backing", action="store_false",
                   help="خلّي الكورال بالصوت الأصلي (ما تحوّله)")
    p.add_argument("--raw", action="store_true",
                   help="بدون تنظيف ما بعد التحويل (للمقارنة)")
    p.add_argument("--vocal-gain", type=float, default=1.0)
    p.add_argument("--backing-gain", type=float, default=0.8)
    p.add_argument("--lufs", type=float, default=-14.0)
    p.add_argument("--tag-audio", help="ملف صوت قصير (مثلاً 'AI cover') يُضاف بالبداية")
    p.add_argument("--label", default="AI-generated voice conversion. Not the original artist.")
    p.add_argument("--device", help="cuda:0 أو cpu")
    a = p.parse_args()

    song = Path(a.song).resolve()
    out = Path(a.out).resolve()
    work = out / "stems"
    work.mkdir(parents=True, exist_ok=True)
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg مش موجود")

    log("1/5 فصل الفوكال عن الموسيقى")
    s1 = separate(song, VOCAL_MODEL, work)
    vocals, inst = s1["vocals"], s1["instrumental"]

    backing = None
    lead = vocals
    if not a.no_backing:
        log("2/5 فصل الصوت الرئيسي عن الكورال")
        s2 = separate(vocals, KARAOKE_MODEL, work)
        lead = s2.get("vocals", vocals)
        backing = s2.get("instrumental") or s2.get("karaoke")

    lead_wet = None
    if not a.no_dereverb:
        log("3/5 إزالة الصدى")
        s3 = separate(lead, DEREVERB_MODEL, work)
        lead_wet = s3.get("reverb")       # الصدى لحاله
        lead = s3.get("noreverb", lead)

    log("4/5 تحويل الصوت")
    rvc = load_rvc(a, work / "rvc_models")
    raw = work / "lead_rvc_raw.wav"
    convert(rvc, lead, raw, a)
    ref = load(lead)
    v = match_len(load(raw), ref)[0][:, :ref.shape[1]]
    if not a.raw:
        log("   تنظيف: بوابة السكوت + de-esser + مطابقة الترددات")
        v = deess(v)
        v = match_tone(v, ref)
        v = gate_like(v, ref)
    converted = work / "lead_converted.wav"
    sf.write(converted, v.T, SR, subtype="FLOAT")
    a._ref_rms = float(np.sqrt((ref ** 2).mean()))
    if lead_wet is not None and a.reverb is None:
        a.reverb = estimate_reverb(lead, lead_wet, 0.18)
        log(f"   صدى الأغنية الأصلية المقدّر: {a.reverb:.2f}")
    if a.reverb is None:
        a.reverb = 0.18

    if backing is not None and a.convert_backing:
        log("   تحويل الكورال كمان (عشان ما يضل صوت المغني الأصلي)")
        b_raw = work / "backing_rvc_raw.wav"
        convert(rvc, backing, b_raw, a)
        bref = load(backing)
        b = match_len(load(b_raw), bref)[0][:, :bref.shape[1]]
        if not a.raw:
            b = gate_like(deess(b), bref)
        b *= np.sqrt((bref ** 2).mean()) / max(np.sqrt((b ** 2).mean()), 1e-9)
        backing = work / "backing_converted.wav"
        sf.write(backing, b.T, SR, subtype="FLOAT")

    log("5/5 ميكساج وتصدير")
    wav = out / f"{song.stem}_converted.wav"
    mix(converted, inst, backing, a, wav)
    mp3 = wav.with_suffix(".mp3")
    export_mp3(wav, mp3, a.label)
    log(f"تم: {wav}\n              {mp3}")


if __name__ == "__main__":
    main()
