"""Backward-compatible alias forwarding to `behavioral_playwright.__main__`."""
import importlib as _importlib
import runpy as _runpy
import sys as _sys

if __name__ == "__main__":
    _runpy.run_module("behavioral_playwright", run_name="__main__")
else:
    _sys.modules[__name__] = _importlib.import_module("behavioral_playwright.__main__")
