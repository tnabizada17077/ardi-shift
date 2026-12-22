"""Self-contained ARDI images for Streamlit and the standalone demo."""
from base64 import b64encode
from pathlib import Path

BRAND = Path(__file__).parent / "brand"


def _logo(name):
    data = b64encode((BRAND / (name + ".png")).read_bytes()).decode("ascii")
    return f'<img src="data:image/png;base64,{data}" alt="ARDI">'


LIGHT = _logo("ardi-light")
DARK = _logo("ardi")
ICON = _logo("icon")
