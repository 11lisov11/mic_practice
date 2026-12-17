"""PC-only 5 Hz V/f motor model, UART archive and decoder for 1607/1608."""
from unittest.mock import patch
import json
import model_air56_tim1_diag as model
import verify_air56_tim1_diag as checks
from prepare_air56_adc_window import OUT, ELF, PAIR

if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with patch.multiple(model, OUT=OUT, ELF=ELF, PAIR=PAIR):
        model.run()
    with patch.multiple(checks, OUT=OUT, ELF=ELF, PAIR=PAIR):
        data = checks.check_uart()
    assert data["pages"] == 306
    (OUT/"sim_uart_check.json").write_text(json.dumps(data,indent=2))
    print(data)
