"""供 shell 入口使用，不依赖安装到正在迁移的虚拟环境。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from minimax.storage_migration import main  # noqa: E402

if __name__ == "__main__":
    main()
