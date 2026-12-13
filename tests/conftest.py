import gc
import os

import pytest


@pytest.fixture(scope="session")
def desktop():
    tk = pytest.importorskip("tkinter")
    gc.collect()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("SNMP_GUI_REQUIRED") == "1":
            raise
        pytest.skip(f"Graphical session required: {exc}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture(autouse=True)
def isolate_run_output(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
