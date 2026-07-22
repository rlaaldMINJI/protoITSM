"""SQLite 테이블 생성 및 샘플 사용자 데이터"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import init_tables
from seed import seed_users


if __name__ == "__main__":
    init_tables()
    seed_users()
    print("테이블 생성 및 샘플 사용자 데이터 완료")
