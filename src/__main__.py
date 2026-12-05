"""Apify Actor 模块启动入口（python -m src）。"""

import asyncio

from .main import main

if __name__ == "__main__":
    asyncio.run(main())
