
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import uvicorn
from codex_image.webui.app import create_app

root = Path(os.environ["ILAB_PERF_ROOT"])
port = int(os.environ["ILAB_PERF_PORT"])
app = create_app(
    output_root=root / "outputs",
    input_root=root / "inputs",
    source_data_root=root / "source-data",
    api_settings_path=root / "api-settings.json",
    auth_settings_path=root / "auth-settings.json",
    webui_settings_path=root / "webui-settings.json",
    auto_start_queue=False,
)
config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
uvicorn.Server(config).run()
