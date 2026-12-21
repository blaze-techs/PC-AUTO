package dev.pcauto;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Canvas;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.OpenableColumns;
import android.text.Editable;
import android.text.InputType;
import android.text.SpannableStringBuilder;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.text.style.ForegroundColorSpan;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.Charset;
import java.util.ArrayList;
import java.util.List;

/**
 * PC Auto remote.
 *
 * One screen: pair with the PC, watch its screen live, talk to it, send files,
 * and steer the task (start / pause / stop / approve / take over).
 */
public class MainActivity extends Activity {

    private static final int BG = Color.parseColor("#0B0D10");
    private static final int SURFACE = Color.parseColor("#12151A");
    private static final int TEXT = Color.parseColor("#E6E8EB");
    private static final int MUTED = Color.parseColor("#8B949E");
    private static final int ACCENT = Color.parseColor("#4FC3F7");
    private static final int WARN = Color.parseColor("#FFB74D");
    private static final int ERROR = Color.parseColor("#FF6B6B");
    private static final int OK = Color.parseColor("#81C784");
    private static final int REQ_AUDIO = 11;
    private static final int REQ_FILE = 12;
    private static final int REQ_VCD = 13;
    private static final int STAGE_ID = 0x0CA001;
    private static final int PANEL_SCREEN = 0;
    private static final int PANEL_PAD = 1;
    private static final int PANEL_CAMERA = 2;
    private static final int PANEL_TOOLS = 3;
    private static final int PANEL_AI = 4;
    private static final int REQ_CAMERA = 14;
    private static final Charset UTF8 = Charset.forName("UTF-8");

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final WsClient ws = new WsClient();
    private final MicStreamer mic = new MicStreamer();
    private final List<SpannableStringBuilder> logLines = new ArrayList<>();

    private SharedPreferences prefs;
    private String token = "";
    private String host = "";
    private int port = 8765;

    private EditText hostInput;
    private EditText codeInput;
    private EditText promptInput;
    private TextView statusLabel;
    private TextView taskLabel;
    private TextView logView;
    private ImageView preview;
    private ProgressBar progress;
    private ScrollView logScroll;
    private Button connectButton;
    private View padPanel;
    private View cameraPanel;
    private View toolsPanel;
    private Button tabScreen;
    private Button tabPad;
    private Button tabCamera;
    private Button tabTools;
    private SurfaceView cameraSurface;
    private TextView cameraState;
    private Button cameraButton;
    private final CameraStreamer cameraStreamer = new CameraStreamer();
    private long pendingApk = -1;
    private android.content.BroadcastReceiver apkReceiver;
    private int panel = PANEL_SCREEN;
    private TextView padState;
    private Button micButton;

    private Button tabAi;
    private View aiPanel;
    private TextView aiState;
    private TextView aiTranscript;
    private ScrollView aiScroll;
    private EditText aiInput;
    private final List<SpannableStringBuilder> aiLines = new ArrayList<>();
    private String aiToken = "";
    private boolean isAdmin = true;
    private boolean autoLinking;
    private boolean linking;
    private boolean relinked;
    private boolean aiControl = true;
    private String aiModel = "";
    private String pendingDeepLinkCode = "";
    private String pendingDeepLinkPassword = "";
    private boolean pendingDeepLinkNeedsPassword;

    private int facing = android.hardware.Camera.CameraInfo.CAMERA_FACING_BACK;
    private int pcWidth = 1280;
    private int pcHeight = 720;
    private volatile Bitmap frame;

    // Frames arrive faster than they can be decoded. Keep only the newest one
    // pending and decode on a worker thread: posting every frame to the UI
    // thread queued hundreds of megabytes of JPEG and killed the app.
    private final Object frameLock = new Object();
    private byte[] pendingFrame;
    private boolean frameWorkerRunning;

    // ------------------------------------------------------------------ lifecycle
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences("pcauto", MODE_PRIVATE);
        host = prefs.getString("host", "");
        token = prefs.getString("token", "");
        setContentView(buildUi());
        aiToken = prefs.getString("ai_token", "");
        aiControl = prefs.getBoolean("ai_control", true);
        if (!host.isEmpty()) {
            hostInput.setText(host);
        }
        isAdmin = prefs.getBoolean("admin", true);
        handleDeepLink(getIntent());
        if (!token.isEmpty()) {
            log("paired earlier, connecting…", MUTED);
            connect(false);
        } else if (!host.isEmpty() && !prefs.getString("code", "").isEmpty()) {
            codeInput.setText(prefs.getString("code", ""));
            log("linking with the saved code…", MUTED);
            connect(true);
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleDeepLink(intent);
    }

    @Override
    protected void onResume() {
        super.onResume();
        apkReceiver = new android.content.BroadcastReceiver() {
            @Override
            public void onReceive(android.content.Context context, Intent intent) {
                long id = intent.getLongExtra(android.app.DownloadManager.EXTRA_DOWNLOAD_ID, -1);
                if (pendingApk != -1 && id == pendingApk) {
                    log("apk downloaded - opening the installer", OK);
                    Updater.install(MainActivity.this, id);
                    pendingApk = -1;
                }
            }
        };
        registerReceiver(apkReceiver, new android.content.IntentFilter(
                android.app.DownloadManager.ACTION_DOWNLOAD_COMPLETE));
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (apkReceiver != null) {
            unregisterReceiver(apkReceiver);
            apkReceiver = null;
        }
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        mic.stop();
        cameraStreamer.stop();
        ws.close();
    }

    // ----------------------------------------------------------------------- UI
    private int dp(float value) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value,
                getResources().getDisplayMetrics());
    }

    private View buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);

        root.addView(buildHeader());
        root.addView(buildTabs());
        root.addView(buildStage());
        padPanel = buildPad();
        padPanel.setVisibility(View.GONE);
        root.addView(padPanel);
        cameraPanel = buildCameraPanel();
        cameraPanel.setVisibility(View.GONE);
        root.addView(cameraPanel);
        toolsPanel = buildToolsPanel();
        toolsPanel.setVisibility(View.GONE);
        root.addView(toolsPanel);
        aiPanel = buildAiPanel();
        aiPanel.setVisibility(View.GONE);
        root.addView(aiPanel);
        root.addView(buildControls());
        root.addView(buildLog());
        return root;
    }

    private View buildTabs() {
        LinearLayout tabs = new LinearLayout(this);
        tabs.setOrientation(LinearLayout.HORIZONTAL);
        tabs.setPadding(dp(10), 0, dp(10), dp(4));

        tabScreen = new Button(this);
        tabScreen.setText("Screen");
        tabScreen.setAllCaps(false);
        tabScreen.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showPanel(PANEL_SCREEN);
            }
        });
        tabPad = new Button(this);
        tabPad.setText("Gamepad");
        tabPad.setAllCaps(false);
        tabPad.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showPanel(PANEL_PAD);
            }
        });
        tabCamera = new Button(this);
        tabCamera.setText("Camera");
        tabCamera.setAllCaps(false);
        tabCamera.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showPanel(PANEL_CAMERA);
            }
        });
        tabTools = new Button(this);
        tabTools.setText("Tools");
        tabTools.setAllCaps(false);
        tabTools.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showPanel(PANEL_TOOLS);
            }
        });
        tabAi = new Button(this);
        tabAi.setText("AI");
        tabAi.setAllCaps(false);
        tabAi.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showPanel(PANEL_AI);
            }
        });
        tabs.addView(tabScreen, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        tabs.addView(tabPad, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        tabs.addView(tabCamera, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        tabs.addView(tabTools, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        tabs.addView(tabAi, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        return tabs;
    }

    private void showPanel(int which) {
        panel = which;
        if (padPanel == null) {
            return;
        }
        padPanel.setVisibility(which == PANEL_PAD ? View.VISIBLE : View.GONE);
        cameraPanel.setVisibility(which == PANEL_CAMERA ? View.VISIBLE : View.GONE);
        toolsPanel.setVisibility(which == PANEL_TOOLS ? View.VISIBLE : View.GONE);
        if (aiPanel != null) {
            aiPanel.setVisibility(which == PANEL_AI ? View.VISIBLE : View.GONE);
        }
        View stage = findViewById(STAGE_ID);
        if (stage != null) {
            stage.setVisibility(which == PANEL_SCREEN ? View.VISIBLE : View.GONE);
        }
    }

    private View buildStage() {
        FrameLayout stage = new FrameLayout(this);
        stage.setId(STAGE_ID);
        LinearLayout.LayoutParams stageParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        stage.setLayoutParams(stageParams);
        stage.setBackgroundColor(Color.BLACK);

        preview = new ImageView(this);
        preview.setScaleType(ImageView.ScaleType.FIT_CENTER);
        preview.setBackgroundColor(Color.BLACK);
        stage.addView(preview, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        preview.setOnTouchListener(new View.OnTouchListener() {
            @Override
            public boolean onTouch(View v, MotionEvent event) {
                if (event.getAction() == MotionEvent.ACTION_UP) {
                    sendTap(event.getX(), event.getY());
                }
                return true;
            }
        });

        taskLabel = new TextView(this);
        taskLabel.setTextColor(ACCENT);
        taskLabel.setTextSize(12);
        taskLabel.setPadding(dp(10), dp(6), dp(10), dp(6));
        taskLabel.setBackgroundColor(Color.parseColor("#AA000000"));
        FrameLayout.LayoutParams taskParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        taskParams.gravity = Gravity.TOP;
        stage.addView(taskLabel, taskParams);

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setIndeterminate(true);
        progress.setVisibility(View.GONE);
        FrameLayout.LayoutParams progressParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(4));
        progressParams.gravity = Gravity.BOTTOM;
        stage.addView(progress, progressParams);

        return stage;
    }

    private View buildHeader() {
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.VERTICAL);
        header.setBackgroundColor(SURFACE);
        header.setPadding(dp(10), dp(8), dp(10), dp(8));

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        statusLabel = new TextView(this);
        statusLabel.setText("not connected");
        statusLabel.setTextColor(MUTED);
        statusLabel.setTextSize(13);
        LinearLayout.LayoutParams statusParams = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        row.addView(statusLabel, statusParams);

        connectButton = new Button(this);
        connectButton.setText("Connect");
        connectButton.setAllCaps(false);
        connectButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (ws.isOpen()) {
                    ws.close();
                    setStatus("disconnected", MUTED);
                } else {
                    connect(true);
                }
            }
        });
        row.addView(connectButton);
        header.addView(row);

        LinearLayout fields = new LinearLayout(this);
        fields.setOrientation(LinearLayout.HORIZONTAL);
        hostInput = new EditText(this);
        hostInput.setHint("192.168.1.20:8765");
        hostInput.setTextColor(TEXT);
        hostInput.setHintTextColor(MUTED);
        hostInput.setTextSize(13);
        hostInput.setInputType(InputType.TYPE_CLASS_TEXT);
        hostInput.setSingleLine(true);
        fields.addView(hostInput, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1.4f));

        codeInput = new EditText(this);
        codeInput.setHint("code");
        codeInput.setTextColor(TEXT);
        codeInput.setHintTextColor(MUTED);
        codeInput.setTextSize(13);
        codeInput.setInputType(InputType.TYPE_CLASS_NUMBER);
        codeInput.setSingleLine(true);
        fields.addView(codeInput, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 0.6f));
        header.addView(fields);

        TextWatcher autoLink = new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {
            }

            @Override
            public void onTextChanged(CharSequence s, int start, int before, int count) {
            }

            @Override
            public void afterTextChanged(Editable s) {
                scheduleAutoLink();
            }
        };
        hostInput.addTextChangedListener(autoLink);
        codeInput.addTextChangedListener(autoLink);
        return header;
    }

    private View buildControls() {
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackgroundColor(SURFACE);
        panel.setPadding(dp(8), dp(6), dp(8), dp(6));

        LinearLayout promptRow = new LinearLayout(this);
        promptRow.setOrientation(LinearLayout.HORIZONTAL);
        promptRow.setGravity(Gravity.CENTER_VERTICAL);
        promptInput = new EditText(this);
        promptInput.setHint("Tell PC Auto what to do…");
        promptInput.setTextColor(TEXT);
        promptInput.setHintTextColor(MUTED);
        promptInput.setTextSize(13);
        promptInput.setSingleLine(true);
        promptRow.addView(promptInput, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        promptRow.addView(button("Send", ACCENT, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                sendPrompt();
            }
        }));
        panel.addView(promptRow);

        LinearLayout row1 = new LinearLayout(this);
        row1.setOrientation(LinearLayout.HORIZONTAL);
        micButton = button("Mic", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                toggleMic();
            }
        });
        row1.addView(micButton, weight());
        row1.addView(button("Upload", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                pickFile();
            }
        }), weight());
        row1.addView(button("Snapshot", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                requestSnapshot();
            }
        }), weight());
        panel.addView(row1);

        LinearLayout row2 = new LinearLayout(this);
        row2.setOrientation(LinearLayout.HORIZONTAL);
        row2.addView(button("Pause", Color.parseColor("#37474F"), control("pause")), weight());
        row2.addView(button("Take over", Color.parseColor("#37474F"), control("takeover")), weight());
        row2.addView(button("STOP", Color.parseColor("#C62828"), control("stop")), weight());
        panel.addView(row2);

        LinearLayout row3 = new LinearLayout(this);
        row3.setOrientation(LinearLayout.HORIZONTAL);
        row3.addView(button("Approve", OK, control("approve")), weight());
        row3.addView(button("Deny", WARN, control("deny")), weight());
        row3.addView(button("Resume", Color.parseColor("#37474F"), control("start")), weight());
        panel.addView(row3);
        return panel;
    }

    private View buildLog() {
        logScroll = new ScrollView(this);
        logScroll.setBackgroundColor(Color.parseColor("#0E1116"));
        logView = new TextView(this);
        logView.setTextColor(MUTED);
        logView.setTextSize(11);
        logView.setPadding(dp(10), dp(8), dp(10), dp(8));
        logView.setTypeface(android.graphics.Typeface.MONOSPACE);
        logScroll.addView(logView);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(140));
        logScroll.setLayoutParams(params);
        return logScroll;
    }

    private LinearLayout.LayoutParams weight() {
        return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
    }

    private Button button(String label, int colour, View.OnClickListener listener) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextSize(12);
        button.setTextColor(Color.WHITE);
        button.setBackgroundColor(colour);
        button.setPadding(dp(4), dp(2), dp(4), dp(2));
        button.setMinHeight(dp(38));
        button.setOnClickListener(listener);
        return button;
    }

    private View.OnClickListener control(final String action) {
        return new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                JSONObject message = new JSONObject();
                try {
                    message.put("t", "control");
                    message.put("action", action);
                } catch (JSONException ignored) {
                }
                ws.sendText(message.toString());
                log("→ " + action, MUTED);
            }
        };
    }

    // ------------------------------------------------------------------ connect
    /** Entering the IP and the code from PCAuto.exe is the whole pairing step. */
    private void scheduleAutoLink() {
        final String address = hostInput.getText().toString().trim();
        final String code = codeInput.getText().toString().trim();
        if (!AutoLink.shouldPair(address, code, token, ws.isOpen(), autoLinking || linking)) {
            return;
        }
        autoLinking = true;
        ui.postDelayed(new Runnable() {
            @Override
            public void run() {
                autoLinking = false;
                String now = hostInput.getText().toString().trim();
                String digits = codeInput.getText().toString().trim();
                if (ws.isOpen() || now.isEmpty() || digits.length() < 6) {
                    return;
                }
                if (now.equals(address) && digits.equals(code)) {
                    log("linking to " + now + " automatically…", MUTED);
                    connect(true);
                } else {
                    scheduleAutoLink();
                }
            }
        }, 700);
    }

    private void connect(boolean requireCode) {
        String raw = hostInput.getText().toString().trim();
        if (raw.isEmpty()) {
            toast("enter the PC address");
            return;
        }
        if (!raw.contains(":")) {
            raw = raw + ":8765";
        }
        String[] parts = raw.split(":");
        host = parts[0];
        try {
            port = Integer.parseInt(parts[1]);
        } catch (NumberFormatException e) {
            port = 8765;
        }
        prefs.edit().putString("host", host + ":" + port).apply();
        final String code = codeInput.getText().toString().trim();
        if (!code.isEmpty()) {
            prefs.edit().putString("code", code).apply();
        }

        if (token.isEmpty() || (requireCode && !code.isEmpty())) {
            if (code.isEmpty()) {
                toast("enter the 6-digit pairing code");
                return;
            }
            if (linking) {
                return;
            }
            linking = true;
            setStatus("pairing…", WARN);
            new Thread(new Runnable() {
                @Override
                public void run() {
                    try {
                        final JSONObject response = Api.pair("http://" + host + ":" + port, code,
                                "android");
                        token = response.getString("token");
                        isAdmin = response.optBoolean("admin", true);
                        final int caps = response.optJSONArray("caps") == null
                                ? 0 : response.optJSONArray("caps").length();
                        prefs.edit().putString("token", token)
                                .putBoolean("admin", isAdmin).apply();
                        ui.post(new Runnable() {
                            @Override
                            public void run() {
                                linking = false;
                                codeInput.setText("");
                                setStatus(isAdmin ? "admin" : "connected", OK);
                                log("linked to " + host + ":" + port + " - "
                                        + (isAdmin ? "admin access to " + caps + " features"
                                                   : "limited access"), OK);
                                openSocket();
                            }
                        });
                    } catch (final Exception e) {
                        ui.post(new Runnable() {
                            @Override
                            public void run() {
                                linking = false;
                                setStatus("pairing failed", ERROR);
                                log("pairing failed: " + e.getMessage(), ERROR);
                            }
                        });
                    }
                }
            }, "pcauto-pair").start();
            return;
        }
        openSocket();
    }

    private void openSocket() {
        setStatus("connecting…", WARN);
        final boolean[] openedOnce = {false};
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    ws.connect(host, port, "/ws/remote?token=" + Uri.encode(token), false,
                            new WsClient.Listener() {
                                @Override
                                public void onOpen() {
                                    openedOnce[0] = true;
                                    relinked = false;
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            setStatus(isAdmin ? "connected (admin)" : "connected", OK);
                                            connectButton.setText("Disconnect");
                                            checkUpdate(false);
                                            aiStatus();
                                        }
                                    });
                                }

                                @Override
                                public void onText(final String text) {
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            handleMessage(text);
                                        }
                                    });
                                }

                                @Override
                                public void onBinary(final byte[] data) {
                                    queueFrame(data);
                                }

                                @Override
                                public void onClosed(final String reason) {
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            setStatus("disconnected", ERROR);
                                            connectButton.setText("Connect");
                                            mic.stop();
                                            micButton.setText("Mic");
                                            log("socket closed: " + reason, ERROR);
                                            // Rejected before it ever opened: the token was
                                            // revoked on the PC. Pair again with the saved code.
                                            if (AutoLink.shouldRePair(openedOnce[0], relinked,
                                                    prefs.getString("code", ""))) {
                                                relinked = true;
                                                token = "";
                                                prefs.edit().remove("token").apply();
                                                log("token no longer valid - pairing again…", WARN);
                                                codeInput.setText(prefs.getString("code", ""));
                                                connect(true);
                                            }
                                        }
                                    });
                                }
                            });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            setStatus("cannot reach PC", ERROR);
                            log("connect failed: " + e.getMessage(), ERROR);
                        }
                    });
                }
            }
        }, "pcauto-connect").start();
    }

    // ------------------------------------------------------------------- frames
    private void queueFrame(byte[] payload) {
        synchronized (frameLock) {
            pendingFrame = payload;
            if (frameWorkerRunning) {
                return;
            }
            frameWorkerRunning = true;
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                decodeLoop();
            }
        }, "pcauto-frames").start();
    }

    private void decodeLoop() {
        while (true) {
            byte[] payload;
            synchronized (frameLock) {
                payload = pendingFrame;
                pendingFrame = null;
                if (payload == null) {
                    frameWorkerRunning = false;
                    return;
                }
            }
            final Bitmap bitmap = decodeFrame(payload);
            if (bitmap == null) {
                continue;
            }
            ui.post(new Runnable() {
                @Override
                public void run() {
                    if (isFinishing() || isDestroyed()) {
                        return;
                    }
                    preview.setImageBitmap(bitmap);
                    frame = bitmap;
                }
            });
        }
    }

    private Bitmap decodeFrame(byte[] payload) {
        int newline = -1;
        for (int i = 0; i < Math.min(payload.length, 160); i++) {
            if (payload[i] == '\n') {
                newline = i;
                break;
            }
        }
        if (newline < 0 || payload.length - newline - 1 <= 0) {
            return null;
        }
        String header = new String(payload, 0, newline, UTF8);
        String[] parts = header.split(" ");
        if (parts.length >= 4) {
            try {
                pcWidth = Integer.parseInt(parts[2]);
                pcHeight = Integer.parseInt(parts[3]);
            } catch (NumberFormatException ignored) {
            }
        }
        BitmapFactory.Options options = new BitmapFactory.Options();
        // Half resolution keeps the preview smooth on a phone and cuts the
        // decoded size by 4x; tap coordinates stay correct because they are
        // normalised against the bitmap we actually drew.
        options.inSampleSize = pcWidth > 1200 ? 2 : 1;
        options.inPreferredConfig = Bitmap.Config.RGB_565;
        try {
            // Never recycle the previous bitmap: the ImageView may still be
            // drawing it, and recycling it crashed the render thread.
            return BitmapFactory.decodeByteArray(payload, newline + 1,
                    payload.length - newline - 1, options);
        } catch (Throwable t) {
            return null;
        }
    }

    private void sendTap(float touchX, float touchY) {
        Bitmap current = frame;
        if (current == null || !ws.isOpen()) {
            return;
        }
        Matrix inverse = new Matrix();
        if (!preview.getImageMatrix().invert(inverse)) {
            return;
        }
        float[] point = {touchX, touchY};
        inverse.mapPoints(point);
        float nx = point[0] / current.getWidth();
        float ny = point[1] / current.getHeight();
        if (nx < 0 || nx > 1 || ny < 0 || ny > 1) {
            return;
        }
        JSONObject message = new JSONObject();
        try {
            message.put("t", "tap");
            message.put("x", (int) (nx * pcWidth));
            message.put("y", (int) (ny * pcHeight));
        } catch (JSONException ignored) {
        }
        ws.sendText(message.toString());
        log("→ tap " + (int) (nx * pcWidth) + "," + (int) (ny * pcHeight), MUTED);
    }

    private void requestSnapshot() {
        if (!ws.isOpen()) {
            toast("connect first");
            return;
        }
        JSONObject message = new JSONObject();
        try {
            message.put("t", "annotate");
            message.put("shape", new JSONObject().put("kind", "text")
                    .put("x", 40).put("y", 60).put("label", "snapshot requested from phone"));
        } catch (JSONException ignored) {
        }
        ws.sendText(message.toString());
        toast("asked the PC for a snapshot");
    }

    // ----------------------------------------------------------------- messages
    private void handleMessage(String raw) {
        try {
            JSONObject message = new JSONObject(raw);
            String type = message.optString("t");
            if ("state".equals(type)) {
                String state = message.optString("state", "idle");
                setStatus("PC: " + state, "running".equals(state) ? OK : ACCENT);
                progress.setVisibility("running".equals(state) ? View.VISIBLE : View.GONE);
            } else if ("log".equals(type)) {
                String level = message.optString("level", "info");
                int colour = MUTED;
                if ("warn".equals(level)) {
                    colour = WARN;
                } else if ("error".equals(level)) {
                    colour = ERROR;
                } else if ("user".equals(level)) {
                    colour = ACCENT;
                }
                log(message.optString("text"), colour);
            } else if ("step".equals(type)) {
                String description = message.optString("description");
                String error = message.optString("error");
                log("• " + description + (error.isEmpty() ? "" : "  → " + error),
                        error.isEmpty() ? MUTED : ERROR);
            } else if ("task".equals(type)) {
                String goal = message.optString("goal");
                String status = message.optString("status");
                taskLabel.setText(goal + "  [" + status + "]");
                log("task " + status + ": " + goal, ACCENT);
            } else if ("approval_request".equals(type)) {
                log("APPROVAL NEEDED: " + message.optString("description")
                        + " (" + message.optString("reason") + ")", WARN);
                setStatus("waiting for approval", WARN);
                progress.setVisibility(View.GONE);
                askApproval(message);
            } else if ("frame_meta".equals(type)) {
                log("stream " + message.optInt("w") + "x" + message.optInt("h")
                        + " q" + message.optInt("quality"), MUTED);
            } else if ("update".equals(type)) {
                final String version = message.optString("version");
                log("update pushed by the PC: " + version, ACCENT);
                if (Updater.isNewer(version, Updater.VERSION)) {
                    new AlertDialog.Builder(this)
                            .setTitle("PC Auto " + version + " is out")
                            .setMessage("The PC published a newer build of this app.")
                            .setPositiveButton("Download", new android.content.DialogInterface.OnClickListener() {
                                @Override
                                public void onClick(android.content.DialogInterface dialog, int which) {
                                    updateApp();
                                }
                            })
                            .setNegativeButton("Later", null)
                            .show();
                }
            } else if ("camera_status".equals(type)) {
                log("camera " + message.optInt("fps") + " fps", MUTED);
            } else if ("error".equals(type)) {
                log("error: " + message.optString("text"), ERROR);
            }
        } catch (JSONException e) {
            log("bad message: " + raw, ERROR);
        } catch (Throwable t) {
            // One malformed message must never take the whole screen down.
            log("message error: " + t, ERROR);
        }
    }

    private void askApproval(JSONObject message) {
        if (isFinishing() || isDestroyed()) {
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Approve this action?")
                .setMessage(message.optString("description") + "\n\n" + message.optString("reason"))
                .setPositiveButton("Approve", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        sendControl("approve");
                    }
                })
                .setNegativeButton("Deny", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        sendControl("deny");
                    }
                })
                .show();
    }

    private void sendControl(String action) {
        JSONObject message = new JSONObject();
        try {
            message.put("t", "control");
            message.put("action", action);
        } catch (JSONException ignored) {
        }
        ws.sendText(message.toString());
    }

    private void sendPrompt() {
        String text = promptInput.getText().toString().trim();
        if (text.isEmpty()) {
            return;
        }
        if (!ws.isOpen()) {
            toast("connect first");
            return;
        }
        JSONObject message = new JSONObject();
        try {
            message.put("t", "prompt");
            message.put("text", text);
            message.put("mode", "auto");
        } catch (JSONException ignored) {
        }
        ws.sendText(message.toString());
        promptInput.setText("");
        log("you: " + text, ACCENT);
    }

    // --------------------------------------------------------------------- mic
    private void toggleMic() {
        if (!ws.isOpen()) {
            toast("connect first");
            return;
        }
        if (mic.isRunning()) {
            mic.stop();
            micButton.setText("Mic");
            setStatus("mic off", MUTED);
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_AUDIO);
            return;
        }
        boolean started = mic.start(new MicStreamer.Sink() {
            @Override
            public void onPcm(byte[] chunk) {
                ws.sendBinary(chunk);
            }

            @Override
            public void onError(final String message) {
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        log(message, ERROR);
                    }
                });
            }
        });
        if (started) {
            micButton.setText("Stop mic");
            setStatus("listening…", OK);
            log("streaming microphone to the PC", MUTED);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        if (requestCode == REQ_AUDIO && results.length > 0
                && results[0] == PackageManager.PERMISSION_GRANTED) {
            toggleMic();
        } else if (requestCode == REQ_AUDIO) {
            toast("microphone permission denied");
        } else if (requestCode == REQ_CAMERA) {
            if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
                startCamera();
            } else {
                log("camera permission denied", WARN);
            }
        }
    }

    // -------------------------------------------------------------- phone camera
    private View buildCameraPanel() {
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackgroundColor(Color.BLACK);
        panel.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        cameraSurface = new SurfaceView(this);
        panel.addView(cameraSurface, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        cameraSurface.getHolder().addCallback(new SurfaceHolder.Callback() {
            @Override
            public void surfaceCreated(SurfaceHolder holder) {
                cameraStreamer.attach(holder);
            }

            @Override
            public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {
                cameraStreamer.attach(holder);
            }

            @Override
            public void surfaceDestroyed(SurfaceHolder holder) {
            }
        });

        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBackgroundColor(SURFACE);
        bar.setPadding(dp(8), dp(6), dp(8), dp(6));

        cameraButton = button("Start camera", ACCENT, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                toggleCamera();
            }
        });
        bar.addView(cameraButton, weight());
        bar.addView(button("Flip", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                facing = facing == android.hardware.Camera.CameraInfo.CAMERA_FACING_BACK
                        ? android.hardware.Camera.CameraInfo.CAMERA_FACING_FRONT
                        : android.hardware.Camera.CameraInfo.CAMERA_FACING_BACK;
                if (cameraStreamer.isRunning()) {
                    cameraStreamer.stop();
                    startCamera();
                }
            }
        }), weight());
        panel.addView(bar);

        cameraState = new TextView(this);
        cameraState.setTextColor(MUTED);
        cameraState.setTextSize(11);
        cameraState.setPadding(dp(10), dp(4), dp(10), dp(4));
        cameraState.setText("The PC sees this as a webcam at /api/camera/stream.mjpg");
        panel.addView(cameraState);
        return panel;
    }

    private View buildToolsPanel() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(SURFACE);
        scroll.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(8), dp(8), dp(8), dp(8));

        panel.addView(sectionLabel("Power"));
        LinearLayout powerRow1 = new LinearLayout(this);
        powerRow1.setOrientation(LinearLayout.HORIZONTAL);
        powerRow1.addView(button("Sleep", Color.parseColor("#37474F"), power("sleep", true, 0)), weight());
        powerRow1.addView(button("Lock", Color.parseColor("#37474F"), power("lock", false, 0)), weight());
        powerRow1.addView(button("Log off", WARN, power("logoff", true, 0)), weight());
        panel.addView(powerRow1);

        LinearLayout powerRow2 = new LinearLayout(this);
        powerRow2.setOrientation(LinearLayout.HORIZONTAL);
        powerRow2.addView(button("Restart", WARN, power("restart", true, 30)), weight());
        powerRow2.addView(button("Shut down", ERROR, power("shutdown", true, 30)), weight());
        powerRow2.addView(button("Cancel", Color.parseColor("#37474F"), power("cancel", false, 0)), weight());
        panel.addView(powerRow2);

        LinearLayout wakeRow = new LinearLayout(this);
        wakeRow.setOrientation(LinearLayout.HORIZONTAL);
        wakeRow.addView(button("Wake PC (WoL)", OK, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                askWake();
            }
        }), weight());
        wakeRow.addView(button("Find PCs", ACCENT, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                discover();
            }
        }), weight());
        panel.addView(wakeRow);

        panel.addView(sectionLabel("Updates"));
        LinearLayout updateRow = new LinearLayout(this);
        updateRow.setOrientation(LinearLayout.HORIZONTAL);
        updateRow.addView(button("Check", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                checkUpdate(true);
            }
        }), weight());
        updateRow.addView(button("Update app", ACCENT, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                updateApp();
            }
        }), weight());
        updateRow.addView(button("Update PC", ACCENT, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                updatePc();
            }
        }), weight());
        panel.addView(updateRow);

        panel.addView(sectionLabel("AI"));
        LinearLayout aiRow = new LinearLayout(this);
        aiRow.setOrientation(LinearLayout.HORIZONTAL);
        aiRow.addView(button("AI status", ACCENT, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                aiStatus();
                showPanel(PANEL_AI);
            }
        }), weight());
        aiRow.addView(button("Crash log", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showCrashLog();
            }
        }), weight());
        panel.addView(aiRow);

        panel.addView(sectionLabel("Remote desktop"));
        LinearLayout remoteRow = new LinearLayout(this);
        remoteRow.setOrientation(LinearLayout.HORIZONTAL);
        remoteRow.addView(button("AnyDesk", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showAnyDesk();
            }
        }), weight());
        remoteRow.addView(button("spacedesk", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                spacedesk();
            }
        }), weight());
        panel.addView(remoteRow);

        TextView about = new TextView(this);
        about.setTextColor(MUTED);
        about.setTextSize(11);
        about.setPadding(dp(4), dp(12), dp(4), dp(4));
        about.setText("PC Auto " + Updater.VERSION + "\n"
                + "Power off, sleep, restart, wake-on-LAN, phone camera as a webcam, "
                + "and remote updates for both the PC app and this app.");
        panel.addView(about);

        scroll.addView(panel);
        return scroll;
    }

    private TextView sectionLabel(String text) {
        TextView label = new TextView(this);
        label.setText(text);
        label.setTextColor(ACCENT);
        label.setTextSize(12);
        label.setPadding(dp(4), dp(10), dp(4), dp(4));
        return label;
    }

    private View.OnClickListener power(final String action, final boolean confirm, final int delay) {
        return new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (!confirm) {
                    sendPower(action, false, delay);
                    return;
                }
                new AlertDialog.Builder(MainActivity.this)
                        .setTitle(action + " the PC?")
                        .setMessage("This ends the Windows session. Wake-on-LAN can bring it back "
                                + "if the BIOS and network card allow it.")
                        .setPositiveButton("Do it", new android.content.DialogInterface.OnClickListener() {
                            @Override
                            public void onClick(android.content.DialogInterface dialog, int which) {
                                sendPower(action, true, delay);
                            }
                        })
                        .setNegativeButton("Cancel", null)
                        .show();
            }
        };
    }

    private void sendPower(String action, boolean confirm, int delay) {
        JSONObject message = new JSONObject();
        try {
            message.put("t", "power");
            message.put("action", action);
            message.put("confirm", confirm);
            message.put("delay", delay);
        } catch (JSONException ignored) {
        }
        ws.sendText(message.toString());
        log("-> power " + action + (delay > 0 ? " in " + delay + "s" : ""), WARN);
        setStatus("power " + action + " sent", WARN);
    }

    private void askWake() {
        final EditText input = new EditText(this);
        input.setHint("aa:bb:cc:dd:ee:ff");
        input.setTextColor(TEXT);
        input.setText(prefs.getString("wol_mac", ""));
        new AlertDialog.Builder(this)
                .setTitle("Wake the PC")
                .setMessage("Sends a Wake-on-LAN magic packet from this phone.")
                .setView(input)
                .setPositiveButton("Wake", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        final String mac = input.getText().toString().trim();
                        prefs.edit().putString("wol_mac", mac).apply();
                        new Thread(new Runnable() {
                            @Override
                            public void run() {
                                try {
                                    Wol.wake(mac, "255.255.255.255", 9, 4);
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            log("wake packet sent to " + mac, OK);
                                            setStatus("wake sent", OK);
                                        }
                                    });
                                } catch (final Exception e) {
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            log("wake failed: " + e.getMessage(), ERROR);
                                        }
                                    });
                                }
                            }
                        }, "pcauto-wol").start();
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void discover() {
        log("searching the network for PCs...", MUTED);
        new Thread(new Runnable() {
            @Override
            public void run() {
                final List<JSONObject> found = Discovery.scan(2500);
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        if (found.isEmpty()) {
                            log("no PC answered - check the Wi-Fi and that PCAuto.exe is running", WARN);
                            return;
                        }
                        final String[] labels = new String[found.size()];
                        for (int i = 0; i < found.size(); i++) {
                            JSONObject device = found.get(i);
                            labels[i] = device.optString("device", "PC") + "  "
                                    + device.optString("ip") + ":" + device.optInt("port", 8765);
                        }
                        new AlertDialog.Builder(MainActivity.this)
                                .setTitle("PCs found")
                                .setItems(labels, new android.content.DialogInterface.OnClickListener() {
                                    @Override
                                    public void onClick(android.content.DialogInterface dialog, int which) {
                                        JSONObject device = found.get(which);
                                        hostInput.setText(device.optString("ip") + ":"
                                                + device.optInt("port", 8765));
                                        log("selected " + labels[which], ACCENT);
                                    }
                                })
                                .show();
                    }
                });
            }
        }, "pcauto-discover").start();
    }

    private void checkUpdate(final boolean showDialog) {
        if (host.isEmpty()) {
            toast("connect to the PC first");
            return;
        }
        final String base = "http://" + host + ":" + port;
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    final JSONObject info = Updater.check(base, token);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            String latest = info.optString("latest", "?");
                            boolean newer = info.optBoolean("update_available", false);
                            log("updates: app " + Updater.VERSION + " pc " + info.optString("current")
                                    + " latest " + latest + (newer ? " (newer build published)" : ""), MUTED);
                            if (showDialog && newer) {
                                new AlertDialog.Builder(MainActivity.this)
                                        .setTitle("Update available: " + latest)
                                        .setMessage("Install it on the PC, this phone, or both.")
                                        .setPositiveButton("This phone", new android.content.DialogInterface.OnClickListener() {
                                            @Override
                                            public void onClick(android.content.DialogInterface dialog, int which) {
                                                updateApp();
                                            }
                                        })
                                        .setNeutralButton("The PC", new android.content.DialogInterface.OnClickListener() {
                                            @Override
                                            public void onClick(android.content.DialogInterface dialog, int which) {
                                                updatePc();
                                            }
                                        })
                                        .setNegativeButton("Later", null)
                                        .show();
                            }
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            log("update check failed: " + e.getMessage(), WARN);
                        }
                    });
                }
            }
        }, "pcauto-update-check").start();
    }

    private void updateApp() {
        if (host.isEmpty()) {
            toast("connect to the PC first");
            return;
        }
        final String base = "http://" + host + ":" + port;
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject info = Updater.check(base, token);
                    final String latest = info.optString("latest", Updater.VERSION);
                    pendingApk = Updater.download(MainActivity.this, base, token, latest);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            log("downloading PC Auto " + latest + " - install prompt follows", ACCENT);
                            toast("download started");
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            log("apk download failed: " + e.getMessage(), ERROR);
                        }
                    });
                }
            }
        }, "pcauto-apk").start();
    }

    private void updatePc() {
        if (!ws.isOpen()) {
            toast("connect first");
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Update the PC app?")
                .setMessage("PC Auto downloads the newest build and restarts itself.")
                .setPositiveButton("Update", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        final String base = "http://" + host + ":" + port;
                        new Thread(new Runnable() {
                            @Override
                            public void run() {
                                try {
                                    JSONObject body = new JSONObject();
                                    body.put("confirm", true);
                                    final JSONObject result = Api.postJson(base + "/api/update/apply",
                                            token, body.toString());
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            log("pc update: " + result.optString("result",
                                                    result.optString("latest")), ACCENT);
                                        }
                                    });
                                } catch (final Exception e) {
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            log("pc update failed: " + e.getMessage(), ERROR);
                                        }
                                    });
                                }
                            }
                        }, "pcauto-pc-update").start();
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void spacedesk() {
        final String base = "http://" + host + ":" + port;
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    final JSONObject info = Api.getJson(base + "/api/remote/spacedesk", token);
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            log("spacedesk installed=" + info.optBoolean("installed")
                                    + " service=" + info.optString("service"), MUTED);
                            toast(info.optString("hint", "spacedesk status"));
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            log("spacedesk: " + e.getMessage(), WARN);
                        }
                    });
                }
            }
        }, "pcauto-spacedesk").start();
    }

    private void toggleCamera() {
        if (cameraStreamer.isRunning()) {
            cameraStreamer.stop();
            cameraButton.setText("Start camera");
            cameraState.setText("camera stopped");
            log("camera stopped", MUTED);
            return;
        }
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_CAMERA);
            return;
        }
        startCamera();
    }

    private void startCamera() {
        if (!ws.isOpen()) {
            toast("connect to the PC first");
            return;
        }
        boolean ok = cameraStreamer.start(cameraSurface, new CameraStreamer.Sink() {
            @Override
            public void onFrame(final String base64Jpeg, final int width, final int height) {
                ws.sendText(CameraStreamer.message(base64Jpeg, width, height));
            }

            @Override
            public void onError(final String message) {
                ui.post(new Runnable() {
                    @Override
                    public void run() {
                        log("camera: " + message, ERROR);
                        cameraState.setText(message);
                    }
                });
            }
        }, facing);
        cameraButton.setText(ok ? "Stop camera" : "Start camera");
        if (ok) {
            cameraState.setText("streaming to the PC - available there as a webcam");
            log("camera streaming", OK);
        }
    }

    private View buildPad() {
        ScrollView scroll = new ScrollView(this);
        scroll.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(10), dp(6), dp(10), dp(10));
        scroll.addView(col);

        col.addView(padRow(new String[][]{{"LB", "lb"}, {"Y", "y"}, {"X", "x"}, {"RB", "rb"}}, false));
        col.addView(padRow(new String[][]{{"Back", "back"}, {"B", "b"}, {"A", "a"}, {"Start", "start"}}, false));
        col.addView(padRow(new String[][]{{"", ""}, {"Up", "up"}, {"", ""}}, true));
        col.addView(padRow(new String[][]{{"Left", "left"}, {"", ""}, {"Right", "right"}}, true));
        col.addView(padRow(new String[][]{{"", ""}, {"Down", "down"}, {"", ""}}, true));

        LinearLayout sticks = new LinearLayout(this);
        sticks.setOrientation(LinearLayout.HORIZONTAL);
        sticks.setPadding(0, dp(8), 0, dp(8));
        StickView left = new StickView("left");
        StickView right = new StickView("right");
        LinearLayout.LayoutParams stickParams = new LinearLayout.LayoutParams(0, dp(120), 1f);
        stickParams.setMargins(dp(4), 0, dp(4), 0);
        sticks.addView(left, stickParams);
        sticks.addView(right, new LinearLayout.LayoutParams(0, dp(120), 1f));
        col.addView(sticks);

        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        Button reset = new Button(this);
        reset.setText("Reset");
        reset.setAllCaps(false);
        reset.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                JSONObject payload = new JSONObject();
                try {
                    payload.put("kind", "reset");
                } catch (JSONException ignored) {
                }
                sendPad(payload);
                padState.setText("gamepad reset");
            }
        });
        Button anydesk = new Button(this);
        anydesk.setText("Full remote");
        anydesk.setAllCaps(false);
        anydesk.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showAnyDesk();
            }
        });
        Button loadVcd = new Button(this);
        loadVcd.setText(".vcd");
        loadVcd.setAllCaps(false);
        loadVcd.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                pickVcd();
            }
        });
        actions.addView(reset, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        actions.addView(anydesk, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        actions.addView(loadVcd, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        col.addView(actions);

        padState = new TextView(this);
        padState.setTextColor(MUTED);
        padState.setTextSize(12);
        padState.setText("hold buttons, drag the sticks");
        col.addView(padState);
        return scroll;
    }

    private View padRow(String[][] items, boolean dpad) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        for (String[] item : items) {
            if (item[0].isEmpty()) {
                View spacer = new View(this);
                row.addView(spacer, new LinearLayout.LayoutParams(0, dp(48), 1f));
                continue;
            }
            Button button = padButton(item[0], item[1], dpad);
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, dp(48), 1f);
            params.setMargins(dp(3), dp(3), dp(3), dp(3));
            row.addView(button, params);
        }
        return row;
    }

    private Button padButton(String label, final String name, final boolean dpad) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextSize(13);
        button.setOnTouchListener(new View.OnTouchListener() {
            @Override
            public boolean onTouch(View v, MotionEvent event) {
                int action = event.getActionMasked();
                if (action != MotionEvent.ACTION_DOWN && action != MotionEvent.ACTION_UP
                        && action != MotionEvent.ACTION_CANCEL) {
                    return false;
                }
                boolean pressed = action == MotionEvent.ACTION_DOWN;
                JSONObject payload = new JSONObject();
                try {
                    if (dpad) {
                        payload.put("kind", "dpad");
                        payload.put("direction", pressed ? name : "none");
                    } else {
                        payload.put("kind", "button");
                        payload.put("button", name);
                        payload.put("pressed", pressed);
                    }
                } catch (JSONException ignored) {
                }
                sendPad(payload);
                return false;
            }
        });
        return button;
    }

    private void sendPad(final JSONObject payload) {
        if (!ws.isOpen()) {
            toast("connect first");
            return;
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    Api.postJson("http://" + host + ":" + port + "/api/gamepad", token, payload.toString());
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            padState.setText("pad error: " + e.getMessage());
                        }
                    });
                }
            }
        }, "pcauto-pad").start();
    }

    private void showAnyDesk() {
        if (!ws.isOpen()) {
            toast("connect first");
            return;
        }
        log("asking the PC for AnyDesk…", MUTED);
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject response = Api.postJson("http://" + host + ":" + port + "/api/remote/anydesk",
                            token, "{\"action\":\"start\"}");
                    final String message = response.optBoolean("installed")
                            ? "AnyDesk ID: " + response.optString("id", "unknown")
                            + "\n\nPassword: " + response.optString("password", "-")
                            + "\n\nOpen the AnyDesk app on this phone and connect to that ID."
                            : response.optString("hint", "AnyDesk is not installed on the PC.");
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            new AlertDialog.Builder(MainActivity.this)
                                    .setTitle("Full remote desktop")
                                    .setMessage(message)
                                    .setPositiveButton("OK", null)
                                    .show();
                            log("AnyDesk: " + response.optString("id", "n/a"), OK);
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            log("AnyDesk failed: " + e.getMessage(), ERROR);
                        }
                    });
                }
            }
        }, "pcauto-anydesk").start();
    }

    private void pickVcd() {
        if (!ws.isOpen()) {
            toast("connect first");
            return;
        }
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        try {
            startActivityForResult(intent, REQ_VCD);
        } catch (Exception e) {
            toast("no file picker available");
        }
    }

    /** Virtual stick: drag inside the circle, released back to centre. */
    private class StickView extends View {
        private final String side;
        private float nx = 0f;
        private float ny = 0f;
        private long lastSent = 0L;

        StickView(String side) {
            super(MainActivity.this);
            this.side = side;
            setBackgroundColor(SURFACE);
        }

        @Override
        protected void onDraw(Canvas canvas) {
            Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
            float radius = Math.min(getWidth(), getHeight()) / 2f - dp(4);
            paint.setColor(Color.parseColor("#2F3640"));
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(dp(2));
            canvas.drawCircle(getWidth() / 2f, getHeight() / 2f, radius, paint);
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(ACCENT);
            canvas.drawCircle(getWidth() / 2f + nx * radius * 0.6f,
                    getHeight() / 2f + ny * radius * 0.6f, dp(16), paint);
            paint.setColor(MUTED);
            paint.setTextSize(dp(10));
            canvas.drawText(side, dp(8), dp(16), paint);
        }

        @Override
        public boolean onTouchEvent(MotionEvent event) {
            float halfW = Math.max(1f, getWidth() / 2f - dp(16));
            float halfH = Math.max(1f, getHeight() / 2f - dp(16));
            nx = Math.max(-1f, Math.min(1f, (event.getX() - getWidth() / 2f) / halfW));
            ny = Math.max(-1f, Math.min(1f, (event.getY() - getHeight() / 2f) / halfH));
            int action = event.getActionMasked();
            if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
                nx = 0f;
                ny = 0f;
                sendStick();
            } else {
                long now = SystemClock.uptimeMillis();
                if (now - lastSent >= 40) {
                    lastSent = now;
                    sendStick();
                }
            }
            invalidate();
            return true;
        }

        private void sendStick() {
            JSONObject payload = new JSONObject();
            try {
                payload.put("kind", "stick");
                payload.put("stick", side);
                payload.put("x", (double) nx);
                payload.put("y", (double) ny);
            } catch (JSONException ignored) {
            }
            sendPad(payload);
        }
    }

    // --------------------------------------------------------------------- AI
    private View buildAiPanel() {
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackgroundColor(BG);
        panel.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        aiState = new TextView(this);
        aiState.setTextColor(MUTED);
        aiState.setTextSize(11);
        aiState.setPadding(dp(10), dp(6), dp(10), dp(6));
        aiState.setBackgroundColor(SURFACE);
        aiState.setText("AI: connect to the PC to check");
        panel.addView(aiState);

        aiScroll = new ScrollView(this);
        aiTranscript = new TextView(this);
        aiTranscript.setTextColor(TEXT);
        aiTranscript.setTextSize(13);
        aiTranscript.setPadding(dp(10), dp(8), dp(10), dp(8));
        aiScroll.addView(aiTranscript);
        panel.addView(aiScroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        LinearLayout inputRow = new LinearLayout(this);
        inputRow.setOrientation(LinearLayout.HORIZONTAL);
        inputRow.setGravity(Gravity.CENTER_VERTICAL);
        inputRow.setBackgroundColor(SURFACE);
        inputRow.setPadding(dp(8), dp(6), dp(8), dp(6));
        aiInput = new EditText(this);
        aiInput.setHint("Ask the AI, or tell it what to do on the PC");
        aiInput.setTextColor(TEXT);
        aiInput.setHintTextColor(MUTED);
        aiInput.setTextSize(13);
        aiInput.setSingleLine(true);
        inputRow.addView(aiInput, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        inputRow.addView(button("Send", ACCENT, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                aiSend();
            }
        }));
        panel.addView(inputRow);

        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        actions.setBackgroundColor(SURFACE);
        actions.setPadding(dp(6), 0, dp(6), dp(6));
        actions.addView(button("Share", OK, new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                aiLinkDialog("");
            }
        }), weight());
        actions.addView(button("Control", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                aiControl = !aiControl;
                prefs.edit().putBoolean("ai_control", aiControl).apply();
                aiLog(aiControl ? "the AI may act on the PC" : "chat only - the AI cannot act",
                        aiControl ? OK : WARN);
                refreshAiState();
            }
        }), weight());
        actions.addView(button("Model", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                aiModelDialog();
            }
        }), weight());
        actions.addView(button("Clear", Color.parseColor("#37474F"), new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                aiLines.clear();
                aiTranscript.setText("");
                new Thread(new Runnable() {
                    @Override
                    public void run() {
                        try {
                            Api.postJson("http://" + host + ":" + port + "/api/ai/reset",
                                    aiToken(), "{}");
                        } catch (Exception ignored) {
                        }
                    }
                }, "pcauto-ai-reset").start();
            }
        }), weight());
        panel.addView(actions);

        aiLog("Paired = admin: screen, input, camera, power, files, gamepad and the AI all"
                + " work with the IP + code, no second link.", MUTED);
        aiLog("Share makes a link code for another phone or a browser (optional).", MUTED);
        return panel;
    }

    /** The pairing token is admin, so it is always preferred over a link token. */
    private String aiToken() {
        return token.isEmpty() ? aiToken : token;
    }

    private void aiLog(final String text, final int colour) {
        if (TextUtils.isEmpty(text)) {
            return;
        }
        onUi(new Runnable() {
            @Override
            public void run() {
                SpannableStringBuilder line = new SpannableStringBuilder(text);
                line.setSpan(new ForegroundColorSpan(colour), 0, line.length(),
                        SpannableStringBuilder.SPAN_EXCLUSIVE_EXCLUSIVE);
                aiLines.add(line);
                while (aiLines.size() > 200) {
                    aiLines.remove(0);
                }
                SpannableStringBuilder builder = new SpannableStringBuilder();
                for (SpannableStringBuilder entry : aiLines) {
                    builder.append(entry).append('\n');
                }
                aiTranscript.setText(builder);
                aiScroll.post(new Runnable() {
                    @Override
                    public void run() {
                        aiScroll.fullScroll(View.FOCUS_DOWN);
                    }
                });
            }
        });
    }

    private void refreshAiState() {
        if (aiState == null) {
            return;
        }
        aiState.setText((aiModel.isEmpty() ? "AI" : aiModel)
                + (aiControl ? "  -  can act" : "  -  chat only")
                + (isAdmin ? "  -  ADMIN" : "  -  not paired"));
    }

    private void aiStatus() {
        if (host.isEmpty() || !ws.isOpen()) {
            return;
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    final JSONObject info = Api.getJson("http://" + host + ":" + port + "/api/ai",
                            aiToken());
                    final JSONObject config = info.optJSONObject("config");
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            if (config == null) {
                                return;
                            }
                            aiModel = config.optString("model", "");
                            String provider = config.optString("label",
                                    config.optString("provider"));
                            boolean ready = config.optBoolean("enabled", false);
                            isAdmin = info.optBoolean("admin", true);
                            aiState.setText((ready ? "" : "no key yet  -  ") + provider
                                    + "  -  " + aiModel
                                    + (aiControl ? "  -  can act" : "  -  chat only")
                                    + (isAdmin ? "  -  ADMIN" : "  -  not paired"));
                            if (isAdmin && !ready) {
                                aiLog("Full admin access - no second link needed. The PC just has"
                                        + " no AI key yet (ai key openai sk-...).", WARN);
                            }
                            if (!ready) {
                                aiLog("The PC has no AI key yet. On the PC run: ai key openai sk-..."
                                        + " (or switch to Ollama, which needs no key).", WARN);
                            }
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            aiLog("AI status failed: " + e.getMessage(), WARN);
                        }
                    });
                }
            }
        }, "pcauto-ai-status").start();
    }

    private void aiSend() {
        final String text = aiInput.getText().toString().trim();
        if (text.isEmpty()) {
            return;
        }
        if (!ws.isOpen()) {
            toast("connect first");
            return;
        }
        aiInput.setText("");
        aiLog("you: " + text, ACCENT);
        final JSONObject body = new JSONObject();
        try {
            body.put("text", text);
            body.put("control", aiControl);
        } catch (JSONException ignored) {
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    final JSONObject result = Api.postJson(
                            "http://" + host + ":" + port + "/api/ai/chat", aiToken(),
                            body.toString());
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            org.json.JSONArray actions = result.optJSONArray("actions");
                            if (actions != null) {
                                for (int i = 0; i < actions.length(); i++) {
                                    JSONObject action = actions.optJSONObject(i);
                                    if (action == null) {
                                        continue;
                                    }
                                    JSONObject outcome = action.optJSONObject("result");
                                    boolean ok = outcome == null || outcome.optBoolean("ok", true);
                                    aiLog("  " + action.optString("tool") + ": "
                                            + (ok ? "done" : outcome.optString("error", "failed")),
                                            ok ? MUTED : ERROR);
                                }
                            }
                            aiLog("ai: " + result.optString("reply", "(no reply)"), TEXT);
                            aiModel = result.optString("model", aiModel);
                            refreshAiState();
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            aiLog("AI failed: " + e.getMessage(), ERROR);
                        }
                    });
                }
            }
        }, "pcauto-ai-chat").start();
    }

    private void aiModelDialog() {
        if (host.isEmpty()) {
            toast("connect to the PC first");
            return;
        }
        final EditText input = new EditText(this);
        input.setHint("model, e.g. gpt-4o-mini");
        input.setText(aiModel);
        input.setTextColor(TEXT);
        new AlertDialog.Builder(this)
                .setTitle("AI model on the PC")
                .setMessage("The model runs on the PC. You can also run: ai model <name>")
                .setView(input)
                .setPositiveButton("Save", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        final String model = input.getText().toString().trim();
                        if (model.isEmpty()) {
                            return;
                        }
                        new Thread(new Runnable() {
                            @Override
                            public void run() {
                                try {
                                    JSONObject body = new JSONObject();
                                    body.put("model", model);
                                    Api.postJson("http://" + host + ":" + port + "/api/ai/config",
                                            aiToken(), body.toString());
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            aiModel = model;
                                            refreshAiState();
                                            aiLog("model set to " + model, OK);
                                        }
                                    });
                                } catch (final Exception e) {
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            aiLog("cannot set the model: " + e.getMessage(), ERROR);
                                        }
                                    });
                                }
                            }
                        }, "pcauto-ai-model").start();
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void aiLinkDialog(String prefilledCode) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(16), dp(8), dp(16), 0);

        final EditText codeField = new EditText(this);
        codeField.setHint("6-character link code");
        codeField.setText(prefilledCode);
        codeField.setTextColor(TEXT);
        codeField.setInputType(InputType.TYPE_CLASS_TEXT);
        box.addView(codeField);

        final EditText passwordField = new EditText(this);
        passwordField.setHint("password (only if the link has one)");
        passwordField.setTextColor(TEXT);
        passwordField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        box.addView(passwordField);

        TextView hint = new TextView(this);
        hint.setTextColor(MUTED);
        hint.setTextSize(11);
        hint.setText("Optional: this phone is already admin through the pairing code.\n"
                + "A share code lets another phone or a browser in: on the PC run\n"
                + "ai link mypassword 30 -> code + QR, or Share in this tab.");
        box.addView(hint);

        new AlertDialog.Builder(this)
                .setTitle("Add another phone or browser")
                .setView(box)
                .setPositiveButton("Redeem", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        redeemAi(codeField.getText().toString().trim(),
                                passwordField.getText().toString());
                    }
                })
                .setNeutralButton("PC settings", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        aiModelDialog();
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void redeemAi(final String code, final String password) {
        if (code.isEmpty()) {
            toast("enter the link code");
            return;
        }
        if (host.isEmpty()) {
            toast("enter the PC address first");
            return;
        }
        final String base = "http://" + host + ":" + port;
        aiLog("linking with code " + code + "...", MUTED);
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject body = new JSONObject();
                    body.put("code", code);
                    body.put("password", password == null ? "" : password);
                    final JSONObject result = Api.postJson(base + "/api/ai/redeem", null,
                            body.toString());
                    aiToken = result.optString("token", "");
                    prefs.edit().putString("ai_token", aiToken).apply();
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            aiLog("linked to " + result.optString("device", "the PC")
                                    + " (" + result.optString("scope", "control") + ")", OK);
                            setStatus("AI linked", OK);
                            refreshAiState();
                            aiStatus();
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            String message = e.getMessage() == null ? "link failed" : e.getMessage();
                            aiLog("link failed: " + message, ERROR);
                            if (message.contains("password")) {
                                aiLinkDialog(code);
                            }
                        }
                    });
                }
            }
        }, "pcauto-ai-link").start();
    }

    private void handleDeepLink(Intent intent) {
        Uri data = intent == null ? null : intent.getData();
        if (data == null || !"pcauto".equals(data.getScheme())) {
            return;
        }
        String linkHost = data.getQueryParameter("host");
        String linkPort = data.getQueryParameter("port");
        String code = data.getQueryParameter("code");
        boolean needsPassword = "1".equals(data.getQueryParameter("password"));
        if (linkHost != null && !linkHost.isEmpty()) {
            hostInput.setText(linkHost + ":"
                    + (linkPort == null || linkPort.isEmpty() ? "8765" : linkPort));
        }
        if (code == null || code.isEmpty()) {
            return;
        }
        showPanel(PANEL_AI);
        aiLog("QR link received: " + code, ACCENT);
        if (needsPassword) {
            aiLinkDialog(code);
        } else {
            redeemAi(code, "");
        }
    }

    private void showCrashLog() {
        String text = App.read(this);
        if (text.trim().isEmpty()) {
            toast("no crashes recorded");
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Crash log")
                .setMessage(text.length() > 4000 ? text.substring(0, 4000) : text)
                .setPositiveButton("Send", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        Intent send = new Intent(Intent.ACTION_SEND);
                        send.setType("text/plain");
                        send.putExtra(Intent.EXTRA_SUBJECT, "PC Auto crash log");
                        send.putExtra(Intent.EXTRA_TEXT, App.read(MainActivity.this));
                        try {
                            startActivity(Intent.createChooser(send, "Send the crash log"));
                        } catch (Exception e) {
                            toast("no app to send it with");
                        }
                    }
                })
                .setNeutralButton("Clear", new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        App.clear(MainActivity.this);
                        toast("crash log cleared");
                    }
                })
                .setNegativeButton("Close", null)
                .show();
    }

    // ------------------------------------------------------------------ uploads
    private void pickFile() {
        if (!ws.isOpen()) {
            toast("connect first");
            return;
        }
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        try {
            startActivityForResult(intent, REQ_FILE);
        } catch (Exception e) {
            toast("no file picker available");
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            return;
        }
        if (requestCode == REQ_VCD) {
            uploadProfile(data.getData());
            return;
        }
        if (requestCode != REQ_FILE) {
            return;
        }
        final Uri uri = data.getData();
        final String name = displayName(uri);
        log("uploading " + name + "…", MUTED);
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    byte[] bytes = readAll(uri);
                    String mime = getContentResolver().getType(uri);
                    if (mime == null) {
                        mime = "application/octet-stream";
                    }
                    JSONObject response = Api.upload("http://" + host + ":" + port, token, name, mime, bytes);
                    final String uploadId = response.optString("upload_id");
                    final String kind = response.optString("kind");
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            JSONObject message = new JSONObject();
                            try {
                                message.put("t", "upload");
                                message.put("upload_id", uploadId);
                                message.put("kind", kind);
                                String note = promptInput.getText().toString().trim();
                                if (!note.isEmpty()) {
                                    message.put("text", note);
                                    promptInput.setText("");
                                }
                            } catch (JSONException ignored) {
                            }
                            ws.sendText(message.toString());
                            log("sent " + name + " (" + kind + ")", OK);
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            log("upload failed: " + e.getMessage(), ERROR);
                        }
                    });
                }
            }
        }, "pcauto-upload").start();
    }

    private void uploadProfile(final Uri uri) {
        final String name = displayName(uri);
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    JSONObject response = Api.uploadProfile("http://" + host + ":" + port, token, name, readAll(uri));
                    final String result = response.optString("result", "loaded");
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            padState.setText(result);
                            log("pad profile: " + result, OK);
                        }
                    });
                } catch (final Exception e) {
                    ui.post(new Runnable() {
                        @Override
                        public void run() {
                            log("profile failed: " + e.getMessage(), ERROR);
                        }
                    });
                }
            }
        }, "pcauto-vcd").start();
    }

    private String displayName(Uri uri) {
        String name = "upload.bin";
        android.database.Cursor cursor = null;
        try {
            cursor = getContentResolver().query(uri, null, null, null, null);
            if (cursor != null && cursor.moveToFirst()) {
                int index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (index >= 0) {
                    name = cursor.getString(index);
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (cursor != null) {
                cursor.close();
            }
        }
        return name;
    }

    private byte[] readAll(Uri uri) throws Exception {
        InputStream stream = getContentResolver().openInputStream(uri);
        if (stream == null) {
            throw new IllegalStateException("cannot open file");
        }
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        byte[] chunk = new byte[65536];
        int read;
        long total = 0;
        while ((read = stream.read(chunk)) > 0) {
            total += read;
            if (total > 200L * 1024 * 1024) {
                stream.close();
                throw new IllegalStateException("file larger than 200 MB");
            }
            buffer.write(chunk, 0, read);
        }
        stream.close();
        return buffer.toByteArray();
    }

    // ------------------------------------------------------------------ helpers
    /** Run on the UI thread, immediately when already there. */
    private void onUi(Runnable action) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            action.run();
        } else {
            ui.post(action);
        }
    }

    private void setStatus(final String text, final int colour) {
        onUi(new Runnable() {
            @Override
            public void run() {
                statusLabel.setText(text);
                statusLabel.setTextColor(colour);
            }
        });
    }

    private void log(final String text, final int colour) {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            ui.post(new Runnable() {
                @Override
                public void run() {
                    log(text, colour);
                }
            });
            return;
        }
        if (TextUtils.isEmpty(text)) {
            return;
        }
        SpannableStringBuilder line = new SpannableStringBuilder(text);
        line.setSpan(new ForegroundColorSpan(colour), 0, line.length(),
                SpannableStringBuilder.SPAN_EXCLUSIVE_EXCLUSIVE);
        logLines.add(line);
        while (logLines.size() > 250) {
            logLines.remove(0);
        }
        SpannableStringBuilder builder = new SpannableStringBuilder();
        for (SpannableStringBuilder entry : logLines) {
            builder.append(entry).append('\n');
        }
        logView.setText(builder);
        logScroll.post(new Runnable() {
            @Override
            public void run() {
                logScroll.fullScroll(View.FOCUS_DOWN);
            }
        });
    }

    private void toast(final String text) {
        onUi(new Runnable() {
            @Override
            public void run() {
                try {
                    Toast.makeText(MainActivity.this, text, Toast.LENGTH_SHORT).show();
                } catch (Throwable ignored) {
                }
            }
        });
    }
}
