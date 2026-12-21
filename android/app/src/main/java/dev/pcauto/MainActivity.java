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
import android.text.InputType;
import android.text.SpannableStringBuilder;
import android.text.TextUtils;
import android.text.style.ForegroundColorSpan;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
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
    private Button tabScreen;
    private Button tabPad;
    private TextView padState;
    private Button micButton;

    private int pcWidth = 1280;
    private int pcHeight = 720;
    private Bitmap frame;

    // ------------------------------------------------------------------ lifecycle
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences("pcauto", MODE_PRIVATE);
        host = prefs.getString("host", "");
        token = prefs.getString("token", "");
        setContentView(buildUi());
        if (!host.isEmpty()) {
            hostInput.setText(host);
        }
        if (!token.isEmpty()) {
            log("paired earlier, connecting…", MUTED);
            connect(false);
        }
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        mic.stop();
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
                showPanel(false);
            }
        });
        tabPad = new Button(this);
        tabPad.setText("Gamepad");
        tabPad.setAllCaps(false);
        tabPad.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showPanel(true);
            }
        });
        tabs.addView(tabScreen, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        tabs.addView(tabPad, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        return tabs;
    }

    private void showPanel(boolean pad) {
        if (padPanel == null) {
            return;
        }
        padPanel.setVisibility(pad ? View.VISIBLE : View.GONE);
        View stage = findViewById(STAGE_ID);
        if (stage != null) {
            stage.setVisibility(pad ? View.GONE : View.VISIBLE);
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

        if (token.isEmpty() || (requireCode && !code.isEmpty())) {
            if (code.isEmpty()) {
                toast("enter the 6-digit pairing code");
                return;
            }
            setStatus("pairing…", WARN);
            new Thread(new Runnable() {
                @Override
                public void run() {
                    try {
                        JSONObject response = Api.pair("http://" + host + ":" + port, code, "android");
                        token = response.getString("token");
                        prefs.edit().putString("token", token).apply();
                        ui.post(new Runnable() {
                            @Override
                            public void run() {
                                codeInput.setText("");
                                openSocket();
                            }
                        });
                    } catch (final Exception e) {
                        ui.post(new Runnable() {
                            @Override
                            public void run() {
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
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    ws.connect(host, port, "/ws/remote?token=" + Uri.encode(token), false,
                            new WsClient.Listener() {
                                @Override
                                public void onOpen() {
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            setStatus("connected", OK);
                                            connectButton.setText("Disconnect");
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
                                    ui.post(new Runnable() {
                                        @Override
                                        public void run() {
                                            handleFrame(data);
                                        }
                                    });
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
    private void handleFrame(byte[] payload) {
        int newline = -1;
        for (int i = 0; i < Math.min(payload.length, 160); i++) {
            if (payload[i] == '\n') {
                newline = i;
                break;
            }
        }
        if (newline < 0) {
            return;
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
        options.inSampleSize = pcWidth > 1600 ? 2 : 1;
        Bitmap bitmap = BitmapFactory.decodeByteArray(payload, newline + 1,
                payload.length - newline - 1, options);
        if (bitmap == null) {
            return;
        }
        preview.setImageBitmap(bitmap);
        Bitmap old = frame;
        frame = bitmap;
        if (old != null && old != bitmap) {
            old.recycle();
        }
    }

    private void sendTap(float touchX, float touchY) {
        if (frame == null || !ws.isOpen()) {
            return;
        }
        Matrix inverse = new Matrix();
        if (!preview.getImageMatrix().invert(inverse)) {
            return;
        }
        float[] point = {touchX, touchY};
        inverse.mapPoints(point);
        float nx = point[0] / frame.getWidth();
        float ny = point[1] / frame.getHeight();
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
            } else if ("error".equals(type)) {
                log("error: " + message.optString("text"), ERROR);
            }
        } catch (JSONException e) {
            log("bad message: " + raw, ERROR);
        }
    }

    private void askApproval(JSONObject message) {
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
        }
    }

    // ------------------------------------------------------------------- gamepad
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
    private void setStatus(String text, int colour) {
        statusLabel.setText(text);
        statusLabel.setTextColor(colour);
    }

    private void log(String text, int colour) {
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

    private void toast(String text) {
        Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
    }
}
