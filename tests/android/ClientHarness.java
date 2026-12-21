import dev.pcauto.Api;
import dev.pcauto.WsClient;
import org.json.JSONObject;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/** Exercises the app's real HTTP + websocket code against a running PC Auto server. */
public class ClientHarness {

    static int failures = 0;

    static void check(String what, boolean ok, String detail) {
        System.out.println((ok ? "PASS " : "FAIL ") + what + (detail.isEmpty() ? "" : "  [" + detail + "]"));
        if (!ok) {
            failures++;
        }
    }

    public static void main(String[] args) throws Exception {
        String host = args[0];
        int port = Integer.parseInt(args[1]);
        String code = args[2];
        String base = "http://" + host + ":" + port;

        // 1. pairing (what the app does on Connect)
        JSONObject paired = Api.pair(base, code, "android-harness");
        String token = paired.getString("token");
        check("pair returns a token", token.length() > 20, "");
        check("pair returns the device name", !paired.optString("device").isEmpty(),
                paired.optString("device"));
        // the code alone must be enough: admin, every capability, no second link
        check("pair grants admin", paired.optBoolean("admin", false), paired.optString("scope"));
        check("pair returns admin scope", "admin".equals(paired.optString("scope")),
                paired.optString("scope"));
        check("pair lists capabilities", paired.optJSONArray("caps") != null
                && paired.optJSONArray("caps").length() >= 10,
                paired.optJSONArray("caps") == null ? "none"
                        : String.valueOf(paired.optJSONArray("caps").length()));
        check("pair reports the AI as linked", paired.optJSONObject("ai") != null
                && paired.optJSONObject("ai").optBoolean("linked", false), "");

        // 2. AI status (what the AI tab does when it opens)
        JSONObject status = Api.getJson(base + "/api/ai", token);
        JSONObject config = status.getJSONObject("config");
        check("ai status has config.model", config.has("model"), config.optString("model"));
        check("ai status has config.enabled", config.has("enabled"), "");
        check("ai status has plugins", status.optJSONArray("plugins") != null, "");
        check("ai status says this token is admin", status.optBoolean("admin", false), "");
        check("ai status needs no link", !status.optBoolean("needs_link", true), "");

        // chat straight with the pairing token - no link code involved
        JSONObject direct = new JSONObject();
        direct.put("text", "what is on screen?");
        JSONObject directReply = Api.postJson(base + "/api/ai/chat", token, direct.toString());
        check("chat works with the pairing token", !directReply.optString("reply").isEmpty(),
                directReply.optString("reply"));

        // every feature answers the pairing token
        String[] paths = {"/api/state", "/api/power", "/api/gamepad", "/api/camera/status",
                "/api/update", "/api/discover", "/api/remote/anydesk"};
        for (String path : paths) {
            boolean ok;
            try {
                Api.getJson(base + path, token);
                ok = true;
            } catch (Exception e) {
                ok = false;
            }
            check("admin token reaches " + path, ok, "");
        }

        // 3. link + redeem (what the Link button does)
        JSONObject body = new JSONObject();
        body.put("password", "harness-pw");
        body.put("scope", "control");
        JSONObject link = Api.postJson(base + "/api/ai/link", token, body.toString());
        String linkCode = link.optString("code");
        check("link returns a 6 char code", linkCode.length() == 6, linkCode);
        check("link returns a deep link", link.optString("deep_link").startsWith("pcauto://ai?"),
                link.optString("deep_link"));
        check("link returns a QR image", link.optString("qr_png").startsWith("data:image/png"),
                "");

        boolean wrongPasswordRejected = false;
        try {
            JSONObject bad = new JSONObject();
            bad.put("code", linkCode);
            bad.put("password", "wrong");
            Api.postJson(base + "/api/ai/redeem", null, bad.toString());
        } catch (Exception e) {
            wrongPasswordRejected = true;
        }
        check("wrong link password is rejected", wrongPasswordRejected, "");

        JSONObject good = new JSONObject();
        good.put("code", linkCode);
        good.put("password", "harness-pw");
        JSONObject redeemed = Api.postJson(base + "/api/ai/redeem", null, good.toString());
        String aiToken = redeemed.optString("token");
        check("redeem returns an ai token", aiToken.length() > 20, "");

        // 4. chat with the linked token
        JSONObject chatBody = new JSONObject();
        chatBody.put("text", "hello from the phone");
        chatBody.put("control", true);
        JSONObject chat = Api.postJson(base + "/api/ai/chat", aiToken, chatBody.toString());
        check("chat returns a reply", !chat.optString("reply").isEmpty(), chat.optString("reply"));
        check("chat reports the model", !chat.optString("model").isEmpty(),
                chat.optString("model"));
        check("chat lists tool actions", chat.optJSONArray("actions") != null, "");

        // 5. websocket: connect, send a prompt, receive frames/events, close cleanly
        final CountDownLatch opened = new CountDownLatch(1);
        final AtomicInteger texts = new AtomicInteger();
        final AtomicInteger binaries = new AtomicInteger();
        final AtomicInteger closed = new AtomicInteger();
        WsClient ws = new WsClient();
        ws.connect(host, port, "/ws/remote?token=" + token, false, new WsClient.Listener() {
            public void onOpen() {
                opened.countDown();
            }

            public void onText(String text) {
                texts.incrementAndGet();
            }

            public void onBinary(byte[] data) {
                binaries.incrementAndGet();
            }

            public void onClosed(String reason) {
                closed.incrementAndGet();
            }
        });
        check("websocket opens", opened.await(5, TimeUnit.SECONDS), "");
        JSONObject prompt = new JSONObject();
        prompt.put("t", "prompt");
        prompt.put("text", "open notepad");
        prompt.put("mode", "auto");
        ws.sendText(prompt.toString());
        Thread.sleep(2500);
        check("websocket receives events after a command", texts.get() > 0, "texts=" + texts.get());

        // closing must not throw on the reader thread (that used to crash the app)
        Throwable[] readerCrash = new Throwable[1];
        Thread.setDefaultUncaughtExceptionHandler(new Thread.UncaughtExceptionHandler() {
            public void uncaughtException(Thread t, Throwable e) {
                readerCrash[0] = e;
            }
        });
        ws.close();
        Thread.sleep(1200);
        check("closing the socket does not crash the reader", readerCrash[0] == null,
                String.valueOf(readerCrash[0]));
        check("close callback fired once", closed.get() == 1, "closed=" + closed.get());
        check("socket reports closed", !ws.isOpen(), "");

        // 6. reconnect after close still works
        WsClient again = new WsClient();
        final CountDownLatch second = new CountDownLatch(1);
        again.connect(host, port, "/ws/remote?token=" + token, false, new WsClient.Listener() {
            public void onOpen() {
                second.countDown();
            }

            public void onText(String text) {
            }

            public void onBinary(byte[] data) {
            }

            public void onClosed(String reason) {
            }
        });
        check("reconnect works", second.await(5, TimeUnit.SECONDS), "");
        again.close();

        System.out.println(failures == 0 ? "ALL CHECKS PASSED" : failures + " CHECK(S) FAILED");
        System.exit(failures == 0 ? 0 : 1);
    }
}
