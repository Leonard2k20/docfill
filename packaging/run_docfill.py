"""Entry point for the packaged app (PyInstaller)."""
import multiprocessing

from docfill.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
