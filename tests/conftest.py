import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    import PySide6.QtCore  # noqa: F401
except ImportError:
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fake_qt"))

try:
    import nio  # noqa: F401
except ImportError:  # matrix-nio が無い環境向けの最小スタブ
    import types
    _nio = types.ModuleType("nio")

    class ErrorResponse:  # noqa: D401
        pass
    _nio.ErrorResponse = ErrorResponse
    sys.modules["nio"] = _nio
