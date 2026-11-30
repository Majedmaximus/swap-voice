#!/usr/bin/env python3
"""واجهة Voice Swap: بتفتح بالمتصفح كأنها تطبيق."""
import glob
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import gradio as gr

HERE = Path(__file__).resolve().parent
OUT_ROOT = HERE / "results"


def _path(f):
    if f is None:
        return None
    return f if isinstance(f, str) else f.name


def make_tag(text):
    if not text.strip():
        return None
    try:
        from gtts import gTTS
        p = Path(tempfile.gettempdir()) / "voice_swap_ai_tag.mp3"
        gTTS(text, lang="en").save(str(p))
        return str(p)
    except Exception as e:  # بدون إنترنت
        print("AI tag skipped:", e)
        return None


def run(song, model, index, pitch, f0, index_rate, protect, auto_reverb, reverb,
        vocal_gain, separate_backing, convert_backing, remove_reverb, clean,
        add_tag, tag_text):
    song, model, index = _path(song), _path(model), _path(index)
    if not song or not model:
        yield "❌ لازم ترفع الأغنية وموديل الصوت (.pth)", None, None
        return

    out = OUT_ROOT / Path(song).stem
    shutil.rmtree(out, ignore_errors=True)
    args = [sys.executable, "-u", str(HERE / "voice_swap.py"), song,
            "--model", model, "--out", str(out),
            "--pitch", str(int(pitch)), "--f0", f0,
            "--index-rate", str(index_rate), "--protect", str(protect),
            "--vocal-gain", str(vocal_gain)]
    if not auto_reverb:
        args += ["--reverb", str(reverb)]
    if not convert_backing:
        args.append("--keep-backing")
    if not clean:
        args.append("--raw")
    if index:
        args += ["--index", index]
    if not separate_backing:
        args.append("--no-backing")
    if not remove_reverb:
        args.append("--no-dereverb")
    if add_tag:
        tag = make_tag(tag_text)
        if tag:
            args += ["--tag-audio", tag]

    log = "⏳ بلّشنا... (أول مرة بيحمّل موديلات الفصل، ممكن ياخد وقت)\n"
    yield log, None, None
    proc = subprocess.Popen(args, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace")
    for line in proc.stdout:
        if "[voice-swap]" in line or "Error" in line or "error" in line:
            log += line
            yield log, None, None
    proc.wait()

    mp3s = sorted(glob.glob(str(out / "*_converted.mp3")))
    if proc.returncode != 0 or not mp3s:
        yield log + "\n❌ صار خطأ. انسخ النص فوق وابعته.", None, None
        return
    vocal = out / "stems" / "lead_converted.wav"
    yield log + "\n✅ خلصت!", mp3s[-1], str(vocal) if vocal.exists() else None


CSS = "body, .gradio-container {direction: rtl; font-family: Tahoma, sans-serif}"

with gr.Blocks(title="Voice Swap", css=CSS, theme=gr.themes.Soft()) as ui:
    gr.Markdown("# 🎤 Voice Swap\nارفع أغنية وموديل صوت، واضغط **حوّل**.")
    with gr.Row():
        with gr.Column():
            song = gr.Audio(label="🎵 الأغنية", type="filepath")
            model = gr.File(label="🧠 موديل الصوت (.pth)", file_types=[".pth"])
            index = gr.File(label="📇 ملف index (اختياري)", file_types=[".index"])
            with gr.Accordion("⚙️ إعدادات", open=False):
                pitch = gr.Slider(-12, 12, 0, step=1,
                                  label="نقل الطبقة (أنثى ← ذكر: -12، ذكر ← أنثى: +12)")
                f0 = gr.Radio(["rmvpe", "crepe", "harvest"], value="rmvpe",
                              label="خوارزمية الطبقة (rmvpe الأفضل للعُرَب)")
                index_rate = gr.Slider(0, 1, 0.6, step=0.05, label="قرب النبرة من الموديل")
                protect = gr.Slider(0, 0.5, 0.33, step=0.01, label="حماية الحروف والنَّفَس")
                auto_reverb = gr.Checkbox(True, label="صدى تلقائي (نفس صدى الأغنية الأصلية)")
                reverb = gr.Slider(0, 0.5, 0.18, step=0.01, label="الصدى (إذا مش تلقائي)")
                vocal_gain = gr.Slider(0.5, 1.5, 1.0, step=0.05, label="علو الصوت")
                separate_backing = gr.Checkbox(True, label="فصل الكورال")
                convert_backing = gr.Checkbox(True, label="حوّل الكورال كمان (ما يضل صوت المغني الأصلي)")
                remove_reverb = gr.Checkbox(True, label="إزالة الصدى الأصلي")
                clean = gr.Checkbox(True, label="تنظيف بعد التحويل (طنين، س/ش، توازن الترددات)")
            add_tag = gr.Checkbox(True, label="علامة AI صوتية بالبداية")
            tag_text = gr.Textbox("AI cover", label="نص العلامة")
            btn = gr.Button("🚀 حوّل", variant="primary", size="lg")
        with gr.Column():
            log = gr.Textbox(label="الحالة", lines=12)
            result = gr.Audio(label="🎧 النتيجة", type="filepath")
            vocal = gr.Audio(label="🎤 الصوت لحاله (لكشف النشاز)", type="filepath")

    btn.click(run, [song, model, index, pitch, f0, index_rate, protect, auto_reverb,
                    reverb, vocal_gain, separate_backing, convert_backing,
                    remove_reverb, clean, add_tag, tag_text],
              [log, result, vocal])

if __name__ == "__main__":
    OUT_ROOT.mkdir(exist_ok=True)
    ui.queue().launch(inbrowser=True,
                      share=os.environ.get("VS_SHARE") == "1")
