"""入口：python -m ghc_media --config config.json"""

from .server import main

if __name__ == "__main__":
    raise SystemExit(main())
