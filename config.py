"""共用設定：資料庫連線、賽季資訊、作者資訊。

資料庫與管理員密碼可用環境變數覆寫；沒有設定時使用下面的預設值（本機開發用）。
"""
import os
import secrets
from datetime import date

DB_CONFIG = {
    "dbname": os.environ.get("NBA_DB_NAME", "nba"),
    "user": os.environ.get("NBA_DB_USER", "postgres"),
    "password": os.environ.get("NBA_DB_PASSWORD", "123456"),
    "host": os.environ.get("NBA_DB_HOST", "localhost"),
    "port": os.environ.get("NBA_DB_PORT", "5432"),
}

# 管理員登入密碼（請在正式展示前用環境變數 NBA_ADMIN_PASSWORD 改掉）
ADMIN_PASSWORD = os.environ.get("NBA_ADMIN_PASSWORD", "admin2025")

# Flask session 加密金鑰；沒設定就每次啟動隨機產生
SECRET_KEY = os.environ.get("NBA_SECRET_KEY") or secrets.token_hex(32)

SEASON = "2025-26"
SEASON_START = date(2025, 10, 21)  # 2025-26 例行賽開幕日

# 球員排行榜預設的最低出賽場次
DEFAULT_MIN_GP = 10

AUTHOR = {
    "name": "林奕廷",
    "school": "國立政治大學",
    "department": "中國文學系",
    "class": "一年乙班",
    "student_id": "115101050",
}
