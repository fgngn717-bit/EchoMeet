"""pytest 根配置：保证未安装时也能从 src layout 导入 echomeet。"""

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))