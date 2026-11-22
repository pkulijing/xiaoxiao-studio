package cn.minimax.videomp3;
import java.io.File;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;

/** Run on the UI thread: ownership must transfer or the temporary file must be deleted. */
public final class ResultDelivery implements Runnable {
    private final File target;
    private final BooleanSupplier destroyed;
    private final Consumer<File> publish;
    public ResultDelivery(File target, BooleanSupplier destroyed, Consumer<File> publish) {
        this.target = target; this.destroyed = destroyed; this.publish = publish;
    }
    @Override public void run() {
        if (destroyed.getAsBoolean()) target.delete();
        else publish.accept(target);
    }
}
