"""Точка входа для собранного neoai-core(.exe)."""
import multiprocessing

from neoai.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
