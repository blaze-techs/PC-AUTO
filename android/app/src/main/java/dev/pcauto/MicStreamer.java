package dev.pcauto;

import android.annotation.SuppressLint;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;

/**
 * Streams microphone audio as raw PCM16 mono @ 16 kHz in 100 ms chunks.
 *
 * The PC does the speech recognition (faster-whisper or the OpenAI API), so the
 * phone only has to push bytes - no on-device model, no wake word, no latency
 * from uploading whole recordings.
 */
public final class MicStreamer {

    public interface Sink {
        void onPcm(byte[] chunk);

        void onError(String message);
    }

    private static final int SAMPLE_RATE = 16000;
    private static final int CHUNK_SAMPLES = 1600; // 100 ms

    private AudioRecord record;
    private volatile boolean running;

    public boolean isRunning() {
        return running;
    }

    @SuppressLint("MissingPermission")
    public boolean start(final Sink sink) {
        if (running) {
            return true;
        }
        int minBuffer = AudioRecord.getMinBufferSize(SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        int bufferSize = Math.max(minBuffer * 2, CHUNK_SAMPLES * 2 * 4);
        try {
            record = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, bufferSize);
        } catch (Exception e) {
            sink.onError("microphone unavailable: " + e.getMessage());
            return false;
        }
        if (record.getState() != AudioRecord.STATE_INITIALIZED) {
            sink.onError("microphone could not be initialised");
            record.release();
            record = null;
            return false;
        }
        running = true;
        record.startRecording();
        Thread thread = new Thread(new Runnable() {
            @Override
            public void run() {
                byte[] buffer = new byte[CHUNK_SAMPLES * 2];
                while (running) {
                    int read = record.read(buffer, 0, buffer.length);
                    if (read > 0) {
                        byte[] chunk = new byte[read];
                        System.arraycopy(buffer, 0, chunk, 0, read);
                        sink.onPcm(chunk);
                    } else if (read < 0) {
                        sink.onError("microphone read error " + read);
                        break;
                    }
                }
            }
        }, "pcauto-mic");
        thread.setDaemon(true);
        thread.start();
        return true;
    }

    public void stop() {
        running = false;
        if (record != null) {
            try {
                record.stop();
            } catch (Exception ignored) {
            }
            record.release();
            record = null;
        }
    }
}
