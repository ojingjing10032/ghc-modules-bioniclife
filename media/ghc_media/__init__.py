"""GhcMediaSearchPy：轻量级纯 Python 图库检索引擎（中文 CLIP INT8 + 本地向量索引）。"""
from __future__ import annotations

import os

# numpy 的 OpenBLAS 默认按核数预留大量内存池；本引擎只做小矩阵乘，单线程足够
for _blas_var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_blas_var, "1")

__version__ = "0.1.0"
SERVICE_NAME = "GhcMediaSearchPy"
