"""`python -m trina` 入口。"""

import sys

if __name__ == "__main__":
    if sys.argv[1:] in (["--version"], ["-V"]):
        from . import __version__

        print(f"trina {__version__}")
        raise SystemExit(0)
    from .cli import main

    raise SystemExit(main())
