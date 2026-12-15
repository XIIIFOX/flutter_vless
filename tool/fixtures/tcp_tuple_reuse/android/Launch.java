package test.vless.tuple;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

public final class Launch extends Activity {
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (!android.os.Build.HARDWARE.startsWith("ranchu")) {
            finish();
            return;
        }
        String arm = getIntent().getStringExtra("arm");
        if (state != null || arm == null || !arm.matches("stock|patched|published"))
            return;
        startService(new Intent(this, TupleVpn.class)
                .putExtra("arm", arm)
                .putExtra("xray", getIntent().getBooleanExtra("xray", false))
                .putExtra("bulk", getIntent().getBooleanExtra("bulk", false)));
    }
}
