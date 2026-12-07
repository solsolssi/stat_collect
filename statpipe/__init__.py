"""통계수집·검수 파이프라인 (수집 → 변환 → 검증 → 알림 → 적재)."""

import importlib.util
import os
import sys

__version__ = "0.2.0"

# openpyxl·xlrd(옛 .xls 읽기)가 설치되지 않은 환경(예: Airflow 전용 가상환경)에서는 함께 들어 있는 _vendor 사본을 쓴다.
# 설치된 openpyxl이 있으면 그쪽이 우선이다.
if importlib.util.find_spec("openpyxl") is None or importlib.util.find_spec("xlrd") is None:
    _vendor = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "_vendor")
    if os.path.isdir(_vendor) and _vendor not in sys.path:
        sys.path.append(_vendor)
