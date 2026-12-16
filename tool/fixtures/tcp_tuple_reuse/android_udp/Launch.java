package test.vless.tuple;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.view.WindowManager;

/** The manifest restricts this entry point to the emulator shell. */
public final class Launch extends Activity {
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        String arm = getIntent().getStringExtra("arm");
        int seconds = getIntent().getIntExtra("seconds", 0);
        if (!android.os.Build.HARDWARE.startsWith("ranchu") || state != null ||
                arm == null || !arm.matches("stock|patched|readback|tuned|pause|guard") ||
                seconds < 5 || seconds > 3600 || seconds % 5 != 0) {
            finish();
            return;
        }
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        startService(new Intent(this, TupleVpn.class).putExtra("arm", arm).putExtra("seconds", seconds));
    }
}
