"""共用設定：資料庫位置、密碼、賽季資訊、作者資訊。

密碼可以用環境變數覆寫（部署到 Vercel 時，在專案的 Environment Variables 設定）：
    SITE_PASSWORD       進入網站的密碼
    NBA_ADMIN_PASSWORD  管理員密碼（新增、修改、刪除球員）
    NBA_SECRET_KEY      Flask session 加密金鑰（可不設，會由上面兩個密碼推算）
"""
import hashlib
import os
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# SQLite 資料庫檔案（由 import_csv.py 產生，已附在專案裡）
DB_PATH = Path(os.environ.get("NBA_DB_PATH", BASE_DIR / "nba.db"))

# 進入網站要輸入的密碼
SITE_PASSWORD = os.environ.get("SITE_PASSWORD", "88888888")

# 管理員密碼
ADMIN_PASSWORD = os.environ.get("NBA_ADMIN_PASSWORD", "admin2025")

# 登入狀態存在加密的 cookie 裡。線上版會同時開好幾個伺服器，所以金鑰必須固定；
# 沒有另外設定時，由兩個密碼推算出來（密碼有用環境變數設定時，金鑰也就不會公開）。
SECRET_KEY = os.environ.get("NBA_SECRET_KEY") or hashlib.sha256(
    f"nba-2025-26|{SITE_PASSWORD}|{ADMIN_PASSWORD}".encode()).hexdigest()

# Vercel 會自動設定 VERCEL 這個環境變數
ON_VERCEL = bool(os.environ.get("VERCEL"))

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
