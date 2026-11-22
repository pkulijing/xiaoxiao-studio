package cn.minimax.videomp3;
import java.io.File;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
public final class ResultDeliveryTest {
    public static void main(String[] args) throws Exception {
        AtomicBoolean destroyed = new AtomicBoolean(false);
        AtomicReference<File> result = new AtomicReference<>();
        File pending = File.createTempFile("pending-", ".mp3", new File(args[0]));
        Runnable callback = new ResultDelivery(pending, destroyed::get, result::set);
        // Worker has queued delivery; destruction runs before that callback.
        destroyed.set(true);
        callback.run();
        if (pending.exists() || result.get() != null) throw new AssertionError("Destroyed activity leaked pending MP3");
        destroyed.set(false);
        File completed = File.createTempFile("completed-", ".mp3", new File(args[0]));
        new ResultDelivery(completed, destroyed::get, result::set).run();
        if (!completed.exists() || result.get() != completed) throw new AssertionError("Live activity lost output");
        // Delivery first: the Activity now owns the output and cleans it on exit.
        destroyed.set(true);
        result.get().delete();
        if (completed.exists()) throw new AssertionError("Owner cleanup failed");
        System.out.println("Result delivery lifecycle tests passed");
    }
}
