package dev.pcauto;

import android.annotation.SuppressLint;
import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.graphics.YuvImage;
import android.hardware.Camera;
import android.util.Base64;
import android.view.SurfaceHolder;
import android.view.SurfaceView;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;

/**
 * Sends the phone camera to the PC as JPEG frames over the existing websocket.
 *
 * The PC republishes them at {@code /api/camera/stream.mjpg}, which is what OBS,
 * VLC or a browser consume - so the phone works as a webcam without any driver
 * on the Windows side. {@link android.hardware.Camera} is deprecated but needs
 * no extra dependency, which keeps the APK buildable with build-tools alone.
 */
@SuppressWarnings("deprecation")
public final class CameraStreamer implements Camera.PreviewCallback {

    public interface Sink {
        void onFrame(String base64Jpeg, int width, int height);

        void onError(String message);
    }

    private Camera camera;
    private SurfaceView preview;
    private Sink sink;
    private volatile boolean running;
    private volatile long lastSent;
    private int intervalMs = 100;          // ~10 fps by default
    private int quality = 55;
    private volatile int frames;

    public boolean isRunning() {
        return running;
    }

    public int framesSent() {
        return frames;
    }

    public void setFps(int fps) {
        intervalMs = Math.max(40, 1000 / Math.max(1, Math.min(30, fps)));
    }

    public void setQuality(int value) {
        quality = Math.max(20, Math.min(90, value));
    }

    @SuppressLint("MissingPermission")
    public boolean start(SurfaceView surface, Sink sink, int facing) {
        if (running) {
            return true;
        }
        this.sink = sink;
        this.preview = surface;
        try {
            camera = Camera.open(facing);
        } catch (Exception e) {
            sink.onError("camera unavailable: " + e.getMessage());
            camera = null;
            return false;
        }
        try {
            Camera.Parameters params = camera.getParameters();
            params.setPreviewFormat(ImageFormat.NV21);
            params.setPreviewFpsRange(10000, 15000);
            camera.setParameters(params);
            if (surface != null && surface.getHolder().getSurface() != null) {
                camera.setPreviewDisplay(surface.getHolder());
            } else {
                camera.setPreviewDisplay(null);
            }
            camera.setPreviewCallback(this);
            camera.startPreview();
        } catch (Exception e) {
            sink.onError("camera start failed: " + e.getMessage());
            release();
            return false;
        }
        running = true;
        return true;
    }

    public void attach(SurfaceHolder holder) {
        if (camera != null && holder != null) {
            try {
                camera.setPreviewDisplay(holder);
            } catch (Exception ignored) {
            }
        }
    }

    public void stop() {
        running = false;
        release();
    }

    private void release() {
        if (camera != null) {
            try {
                camera.setPreviewCallback(null);
                camera.stopPreview();
            } catch (Exception ignored) {
            }
            try {
                camera.release();
            } catch (Exception ignored) {
            }
            camera = null;
        }
    }

    @Override
    public void onPreviewFrame(byte[] data, Camera source) {
        if (!running || sink == null || data == null) {
            return;
        }
        long now = System.currentTimeMillis();
        if (now - lastSent < intervalMs) {
            return;
        }
        lastSent = now;
        Camera.Parameters params = source.getParameters();
        Camera.Size size = params.getPreviewSize();
        YuvImage image = new YuvImage(data, ImageFormat.NV21, size.width, size.height, null);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        image.compressToJpeg(new Rect(0, 0, size.width, size.height), quality, out);
        String encoded = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
        frames++;
        sink.onFrame(encoded, size.width, size.height);
    }

    /** Build the websocket message the PC expects. */
    public static String message(String base64Jpeg, int width, int height) {
        JSONObject message = new JSONObject();
        try {
            message.put("t", "camera");
            message.put("data", base64Jpeg);
            message.put("w", width);
            message.put("h", height);
        } catch (JSONException ignored) {
        }
        return message.toString();
    }
}
