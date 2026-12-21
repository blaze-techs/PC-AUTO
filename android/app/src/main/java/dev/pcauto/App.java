package dev.pcauto;

import android.app.Application;
import android.content.Context;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * Catches anything that still escapes and writes it to {@code crash.log}, so a
 * crash can be read in the app (Tools → Crash log) and sent on instead of
 * disappearing with the process.
 */
public class App extends Application {

    private static final String FILE = "crash.log";
    private static final int MAX_BYTES = 64 * 1024;

    @Override
    public void onCreate() {
        super.onCreate();
        final Thread.UncaughtExceptionHandler previous = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler(new Thread.UncaughtExceptionHandler() {
            @Override
            public void uncaughtException(Thread thread, Throwable error) {
                try {
                    record(App.this, thread, error);
                } catch (Throwable ignored) {
                }
                if (previous != null) {
                    previous.uncaughtException(thread, error);
                }
            }
        });
    }

    public static void record(Context context, Thread thread, Throwable error) {
        StringWriter writer = new StringWriter();
        writer.write(new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(new Date()));
        writer.write("  thread=" + (thread == null ? "?" : thread.getName()));
        writer.write("  android=" + android.os.Build.VERSION.SDK_INT);
        writer.write("  app=" + Updater.VERSION + "\n");
        error.printStackTrace(new PrintWriter(writer));
        writer.write("\n");
        append(context, writer.toString());
    }

    /** Handy for logging handled-but-suspicious errors from the UI. */
    public static void note(Context context, String what, Throwable error) {
        record(context, Thread.currentThread(),
                error == null ? new RuntimeException(what) : error);
    }

    private static synchronized void append(Context context, String text) {
        try {
            File file = new File(context.getFilesDir(), FILE);
            String existing = read(context);
            String combined = text + existing;
            if (combined.length() > MAX_BYTES) {
                combined = combined.substring(0, MAX_BYTES);
            }
            FileOutputStream out = new FileOutputStream(file, false);
            out.write(combined.getBytes("UTF-8"));
            out.close();
        } catch (Throwable ignored) {
        }
    }

    public static String read(Context context) {
        try {
            File file = new File(context.getFilesDir(), FILE);
            if (!file.exists()) {
                return "";
            }
            java.io.InputStream in = new java.io.FileInputStream(file);
            ByteArrayOutputStream buffer = new ByteArrayOutputStream();
            byte[] chunk = new byte[8192];
            int read;
            while ((read = in.read(chunk)) > 0) {
                buffer.write(chunk, 0, read);
            }
            in.close();
            return new String(buffer.toByteArray(), "UTF-8");
        } catch (Throwable t) {
            return "";
        }
    }

    public static void clear(Context context) {
        try {
            new File(context.getFilesDir(), FILE).delete();
        } catch (Throwable ignored) {
        }
    }
}
