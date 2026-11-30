package com.voiceswap.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

/**
 * Voice Swap: واجهة موبايل لسيرفر Voice Swap (Gradio).
 * المعالجة الثقيلة بتصير على السيرفر (Colab أو كمبيوتر فيه كرت شاشة)،
 * والتطبيق بيرفع الملفات وبيعرض النتيجة وبينزّلها.
 */
public class MainActivity extends Activity {
    private static final int FILE_REQ = 7;
    private static final String PREFS = "voiceswap";
    private static final String KEY_URL = "server_url";
    private static final int PURPLE = Color.rgb(108, 60, 230);
    private static final String COLAB_URL =
            "https://colab.research.google.com/github/Majedmaximus/swap-voice/blob/main/voice_swap_colab.ipynb";

    private WebView web;
    private ProgressBar progress;
    private ValueCallback<Uri[]> fileCallback;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().setStatusBarColor(PURPLE);
        // التحويل بياخد دقايق، وإذا الشاشة طفت ممكن ينقطع الاتصال
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);

        // شريط علوي
        LinearLayout bar = new LinearLayout(this);
        bar.setBackgroundColor(PURPLE);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(16), dp(8), dp(8), dp(8));
        TextView title = new TextView(this);
        title.setText("🎤 Voice Swap");
        title.setTextColor(Color.WHITE);
        title.setTextSize(20);
        bar.addView(title, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        Button start = smallButton("🚀 شغّل");
        start.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { openColab(); }
        });
        bar.addView(start);
        Button reload = smallButton("⟳");
        reload.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { web.reload(); }
        });
        bar.addView(reload);
        Button settings = smallButton("⚙");
        settings.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { askServer(); }
        });
        bar.addView(settings);
        root.addView(bar);

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        root.addView(progress, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(4)));

        web = new WebView(this);
        root.addView(web, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        setContentView(root);
        setupWebView();

        String url = prefs().getString(KEY_URL, "");
        String clip = clipboardLink();
        if (clip != null && !clip.equals(url)) {
            showWelcome();
            offerClipboard(clip);
        } else if (url.isEmpty()) {
            showWelcome();
            askServer();
        } else {
            web.loadUrl(url);
        }
    }

    private void setupWebView() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, String u) {
                if (isAudioFile(u)) {
                    download(u, null, guessMime(u));
                    return true;
                }
                return false;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) showOffline();
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView v, int p) {
                progress.setProgress(p);
                progress.setVisibility(p >= 100 ? View.GONE : View.VISIBLE);
            }

            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb,
                                             FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = cb;
                // */* عشان ملفات .pth و .index تبيّن (أندرويد ما بيعرف نوعها)
                Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                i.setType("*/*");
                try {
                    startActivityForResult(Intent.createChooser(i, "اختار ملف"), FILE_REQ);
                } catch (Exception ex) {
                    fileCallback = null;
                    toast("ما في تطبيق ملفات");
                    return false;
                }
                return true;
            }
        });

        web.setDownloadListener(new DownloadListener() {
            public void onDownloadStart(String url, String ua, String cd, String mime, long len) {
                download(url, cd, mime);
            }
        });
    }

    // ------------------------------------------------------------ download
    private boolean isAudioFile(String u) {
        String l = u.toLowerCase();
        return l.contains("/file=") && (l.endsWith(".mp3") || l.endsWith(".wav"))
                || l.endsWith("_converted.mp3") || l.endsWith("_converted.wav");
    }

    private String guessMime(String u) {
        return u.toLowerCase().endsWith(".wav") ? "audio/wav" : "audio/mpeg";
    }

    private void download(String url, String contentDisposition, String mime) {
        if (url.startsWith("blob:") || url.startsWith("data:")) {
            toast("اضغط مطوّل على المشغّل واختار تنزيل");
            return;
        }
        try {
            String name = URLUtil.guessFileName(url, contentDisposition, mime);
            DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url));
            r.setMimeType(mime);
            String cookie = CookieManager.getInstance().getCookie(url);
            if (cookie != null) r.addRequestHeader("Cookie", cookie);
            r.setTitle(name);
            r.setNotificationVisibility(
                    DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
            ((DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE)).enqueue(r);
            toast("⬇️ عم ينزل: " + name + " (مجلد Download)");
        } catch (Exception e) {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        }
    }

    // ------------------------------------------------------------ server URL
    /** إذا نسخت رابط gradio.live من Colab، التطبيق بيلقطه لحاله. */
    private String clipboardLink() {
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            ClipData cd = cm.getPrimaryClip();
            if (cd == null || cd.getItemCount() == 0) return null;
            CharSequence t = cd.getItemAt(0).coerceToText(this);
            if (t == null) return null;
            java.util.regex.Matcher m = java.util.regex.Pattern
                    .compile("https?://[\\w.-]+\\.gradio\\.live/?").matcher(t);
            return m.find() ? m.group() : null;
        } catch (Exception e) {
            return null;
        }
    }

    private void offerClipboard(final String link) {
        new AlertDialog.Builder(this)
                .setTitle("لقيت رابط سيرفر 👌")
                .setMessage(link + "\n\nأتصل فيه؟")
                .setPositiveButton("آه، اتصل", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        prefs().edit().putString(KEY_URL, link).apply();
                        web.loadUrl(link);
                    }
                })
                .setNegativeButton("لا", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        String u = prefs().getString(KEY_URL, "");
                        if (u.isEmpty()) askServer(); else web.loadUrl(u);
                    }
                })
                .show();
    }

    @Override
    protected void onResume() {
        super.onResume();
        // رجعت من Colab ومعك رابط جديد؟
        if (web == null) return;
        String clip = clipboardLink();
        String cur = prefs().getString(KEY_URL, "");
        if (clip != null && !clip.equals(cur) && !clip.equals(lastOffered)) {
            lastOffered = clip;
            offerClipboard(clip);
        }
    }

    private String lastOffered;

    private void askServer() {
        final EditText in = new EditText(this);
        in.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        in.setHint("https://xxxx.gradio.live");
        in.setText(prefs().getString(KEY_URL, ""));
        in.setPadding(dp(20), dp(16), dp(20), dp(16));
        new AlertDialog.Builder(this)
                .setTitle("رابط السيرفر")
                .setMessage("الصق الرابط اللي طلعلك بـ Colab أو على الكمبيوتر (بيخلص بـ gradio.live)")
                .setView(in)
                .setPositiveButton("اتصل", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        String u = in.getText().toString().trim();
                        if (u.isEmpty()) return;
                        if (!u.startsWith("http")) u = "https://" + u;
                        prefs().edit().putString(KEY_URL, u).apply();
                        web.loadUrl(u);
                    }
                })
                .setNegativeButton("إلغاء", null)
                .show();
    }

    private void openColab() {
        toast("شغّل الخلية الأولى 🚀، وانسخ رابط gradio.live، وارجع هون");
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(COLAB_URL)));
        } catch (Exception e) {
            toast("ما في متصفح");
        }
    }

    private void showWelcome() {
        web.loadDataWithBaseURL(null, page(
                "<h2>أهلاً 👋 Voice Swap 3.0</h2>"
                + "<h3>3 خطوات وبتشتغل (ببلاش):</h3>"
                + "<ol><li>اكبس <b>🚀 شغّل</b> فوق، وبيفتحلك Colab</li>"
                + "<li>بـ Colab: <b>Runtime ← Change runtime type ← T4 GPU</b>، وبعدين ▶️ على الخلية الأولى</li>"
                + "<li>لما يطلع رابط <b>gradio.live</b> انسخه وارجع هون. التطبيق بيلقطه لحاله</li></ol>"
                + "<p>💡 أول مرة بياخد 5-10 دقايق. خلّي صفحة Colab مفتوحة طول ما انت شغّال.</p>"
                + "<h3>بالتطبيق:</h3><ul>"
                + "<li>ارفع الأغنية وموديل الصوت (.pth)، واكبس حوّل</li>"
                + "<li>النتيجة: الأغنية كاملة مع الموسيقى، بتنزل بمجلد Download</li></ul>"
                + "<p style='color:#888'>استخدم صوتك أو صوت حدا موافق. النتيجة فيها علامة AI.</p>"),
                "text/html", "utf-8", null);
    }

    private void showOffline() {
        web.loadDataWithBaseURL(null, page(
                "<h2>😕 السيرفر مش شغّال</h2>"
                + "<p>رابط Colab بيتغيّر كل مرة بتشغّله، وبيوقف إذا سكّرت صفحة Colab أو بعد كم ساعة.</p>"
                + "<p>اكبس <b>🚀 شغّل</b> فوق، وشغّل الخلية الأولى، وانسخ الرابط الجديد وارجع هون.</p>"),
                "text/html", "utf-8", null);
    }

    private String page(String body) {
        return "<html dir='rtl'><head><meta name='viewport' content='width=device-width'>"
                + "<style>body{font-family:sans-serif;padding:24px;line-height:1.7;color:#222}"
                + "h2{color:#6c3ce6}</style></head><body>" + body + "</body></html>";
    }

    // ------------------------------------------------------------ misc
    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        if (req == FILE_REQ && fileCallback != null) {
            Uri[] result = null;
            if (res == RESULT_OK && data != null) {
                if (data.getClipData() != null) {
                    int n = data.getClipData().getItemCount();
                    result = new Uri[n];
                    for (int i = 0; i < n; i++) result[i] = data.getClipData().getItemAt(i).getUri();
                } else if (data.getData() != null) {
                    result = new Uri[]{data.getData()};
                }
            }
            fileCallback.onReceiveValue(result);
            fileCallback = null;
            return;
        }
        super.onActivityResult(req, res, data);
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, MODE_PRIVATE);
    }

    private Button smallButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextColor(Color.WHITE);
        b.setBackgroundColor(Color.TRANSPARENT);
        b.setAllCaps(false);
        return b;
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    private void toast(String m) {
        Toast.makeText(this, m, Toast.LENGTH_LONG).show();
    }
}
