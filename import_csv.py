"""把 Kaggle CSV 匯入 PostgreSQL（NBA 2025-26 例行賽）。

用法：
    python import_csv.py [CSV 所在資料夾]

資料夾內需要 Games.csv、Players.csv、PlayerStatistics.csv、TeamStatistics.csv。
每次執行都會先跑 schema.sql 重建資料表，所以可以重複執行。
"""
import sys
from pathlib import Path

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values

from config import DB_CONFIG, SEASON

# NBA 官方 gameId 的格式：第 1 碼是比賽類型（1=季前賽、2=例行賽、4=季後賽、
# 5=附加賽、6=NBA 盃冠軍賽），第 2-3 碼是賽季開始年份。
# 所以 2025-26 例行賽的 gameId 都以 "225" 開頭。
# 這樣篩選可以同時排除季前賽和 NBA 盃冠軍賽（冠軍賽不計入例行賽戰績）。
SEASON_PREFIX = "225"

# 30 支球隊：NBA 官方 teamId -> (三碼縮寫, 分區)
TEAMS = {
    1610612737: ("ATL", "East"), 1610612738: ("BOS", "East"), 1610612739: ("CLE", "East"),
    1610612740: ("NOP", "West"), 1610612741: ("CHI", "East"), 1610612742: ("DAL", "West"),
    1610612743: ("DEN", "West"), 1610612744: ("GSW", "West"), 1610612745: ("HOU", "West"),
    1610612746: ("LAC", "West"), 1610612747: ("LAL", "West"), 1610612748: ("MIA", "East"),
    1610612749: ("MIL", "East"), 1610612750: ("MIN", "West"), 1610612751: ("BKN", "East"),
    1610612752: ("NYK", "East"), 1610612753: ("ORL", "East"), 1610612754: ("IND", "East"),
    1610612755: ("PHI", "East"), 1610612756: ("PHX", "West"), 1610612757: ("POR", "West"),
    1610612758: ("SAC", "West"), 1610612759: ("SAS", "West"), 1610612760: ("OKC", "West"),
    1610612761: ("TOR", "East"), 1610612762: ("UTA", "West"), 1610612763: ("MEM", "West"),
    1610612764: ("WAS", "East"), 1610612765: ("DET", "East"), 1610612766: ("CHA", "East"),
}

STAT_COLS = {  # CSV 欄位 -> 資料庫欄位（球員與球隊共用）
    "points": "pts", "reboundsTotal": "reb", "reboundsOffensive": "oreb",
    "reboundsDefensive": "dreb", "assists": "ast", "steals": "stl", "blocks": "blk",
    "turnovers": "tov", "foulsPersonal": "pf", "fieldGoalsMade": "fgm",
    "fieldGoalsAttempted": "fga", "threePointersMade": "tpm",
    "threePointersAttempted": "tpa", "freeThrowsMade": "ftm", "freeThrowsAttempted": "fta",
}


def none_if_nan(v):
    return None if pd.isna(v) else v


def game_label(label, sub):
    """把 CSV 的比賽標籤翻成中文，例如 NBA 盃小組賽。"""
    if pd.isna(label):
        return None
    if label == "Emirates NBA Cup" and isinstance(sub, str):
        conf = {"East": "東區", "West": "西區"}.get(sub.split()[0], "")
        if "Group" in sub:
            return f"NBA 盃 {conf} {sub.split()[-1]} 組"
        if "Quarterfinal" in sub:
            return f"NBA 盃 {conf}八強"
        if "Semifinal" in sub:
            return f"NBA 盃 {conf}四強"
        return "NBA 盃"
    if label == "NBA Mexico City Game":
        return "NBA 墨西哥城賽"
    return str(label)[:40]


def position_of(row):
    pos = [code for col, code in (("guard", "G"), ("forward", "F"), ("center", "C"))
           if row[col] is True or row[col] == 1 or row[col] == "True"]
    return "-".join(pos) or None


def clean_height_cm(inches):
    """CSV 的身高是英吋；不合理或缺值就存 NULL。"""
    if pd.isna(inches) or not 60 <= inches <= 100:
        return None
    return round(inches * 2.54)


def clean_weight_kg(pounds):
    """CSV 的體重是磅；有些值明顯錯誤（例如 1642419），存 NULL。"""
    if pd.isna(pounds) or not 150 <= pounds <= 350:
        return None
    return round(pounds * 0.4536)


def clean_birth_date(value):
    if pd.isna(value):
        return None
    d = pd.to_datetime(str(value)[:10], errors="coerce")
    return None if pd.isna(d) or not 1975 <= d.year <= 2010 else d.date()


def main(csv_dir):
    csv_dir = Path(csv_dir)
    for name in ("Games.csv", "Players.csv", "PlayerStatistics.csv", "TeamStatistics.csv"):
        if not (csv_dir / name).exists():
            sys.exit(f"找不到 {csv_dir / name}")

    # ---------- 1. 讀取並篩選 CSV ----------
    print(f"步驟 1/6：讀取 Games.csv，篩選 {SEASON} 例行賽…")
    games = pd.read_csv(csv_dir / "Games.csv", low_memory=False)
    games = games[games["gameId"].astype(str).str.startswith(SEASON_PREFIX)]
    games = games[games["hometeamId"].isin(TEAMS) & games["awayteamId"].isin(TEAMS)]
    games = games.dropna(subset=["homeScore", "awayScore"])  # 還沒打的比賽沒有比分
    game_ids = set(games["gameId"])
    print(f"   -> {len(games)} 場比賽（{games['gameDateTimeEst'].min()[:10]} ~ {games['gameDateTimeEst'].max()[:10]}）")

    print("步驟 2/6：讀取 PlayerStatistics.csv（檔案較大，請稍候）…")
    pstats = pd.read_csv(
        csv_dir / "PlayerStatistics.csv", low_memory=False,
        usecols=["personId", "gameId", "playerteamName", "numMinutes", "plusMinusPoints", *STAT_COLS],
    )
    pstats = pstats[pstats["gameId"].isin(game_ids)]
    dnp = pstats["numMinutes"].isna() | (pstats["numMinutes"] <= 0)
    print(f"   -> {len(pstats)} 筆，其中 {dnp.sum()} 筆沒上場（DNP），不匯入")
    pstats = pstats[~dnp]
    active_ids = set(pstats["personId"])

    players = pd.read_csv(csv_dir / "Players.csv", low_memory=False)
    players = players[players["personId"].isin(active_ids)]
    missing = active_ids - set(players["personId"])
    if missing:
        print(f"   ！有 {len(missing)} 位球員不在 Players.csv，他們的數據會被略過")
        pstats = pstats[pstats["personId"].isin(set(players["personId"]))]

    tstats = pd.read_csv(csv_dir / "TeamStatistics.csv", low_memory=False)
    tstats = tstats[tstats["gameId"].isin(game_ids) & tstats["teamId"].isin(TEAMS)]

    # ---------- 2. 寫入資料庫（全部在同一個交易，失敗就整個回復） ----------
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        with conn, conn.cursor() as cur:
            print("步驟 3/6：重建資料表（schema.sql）…")
            cur.execute((Path(__file__).with_name("schema.sql")).read_text(encoding="utf-8"))

            print("步驟 4/6：匯入球隊與比賽…")
            teams = {}
            for _, r in games.iterrows():
                for side in ("home", "away"):
                    tid = int(r[f"{side}teamId"])
                    teams[tid] = (r[f"{side}teamCity"], r[f"{side}teamName"])
            rows = [(tid, f"{city} {nick}", nick, TEAMS[tid][0], city, TEAMS[tid][1])
                    for tid, (city, nick) in sorted(teams.items())]
            res = execute_values(cur, """
                INSERT INTO team (source_team_id, team_name, nickname, abbreviation, city, conference)
                VALUES %s RETURNING source_team_id, team_id""", rows, fetch=True)
            team_map = dict(res)                                   # NBA teamId -> team_id
            nick_map = {nick: team_map[tid] for tid, (_, nick) in teams.items()}  # 隊名 -> team_id

            rows = [(int(r.gameId), SEASON, str(r.gameDateTimeEst)[:10],
                     team_map[int(r.hometeamId)], team_map[int(r.awayteamId)],
                     int(r.homeScore), int(r.awayScore), game_label(r.gameLabel, r.gameSubLabel))
                    for r in games.itertuples()]
            res = execute_values(cur, """
                INSERT INTO game (source_game_id, season, game_date, home_team_id, away_team_id,
                                  final_score_home, final_score_away, game_label)
                VALUES %s RETURNING source_game_id, game_id""", rows, fetch=True)
            game_map = dict(res)
            print(f"   -> {len(team_map)} 支球隊、{len(game_map)} 場比賽")

            print("步驟 5/6：匯入球員…")
            rows = [(int(r["personId"]), r["firstName"], none_if_nan(r["lastName"]) or "",
                     position_of(r), clean_height_cm(r["height"]), clean_weight_kg(r["bodyWeight"]),
                     clean_birth_date(r["birthdate"]), none_if_nan(r["country"]))
                    for _, r in players.iterrows()]
            res = execute_values(cur, """
                INSERT INTO player (source_person_id, first_name, last_name, position,
                                    height_cm, weight_kg, birth_date, country)
                VALUES %s RETURNING source_person_id, player_id""", rows, fetch=True)
            player_map = dict(res)
            print(f"   -> {len(player_map)} 位球員")

            print("步驟 6/6：匯入球員與球隊單場數據…")
            stat_names = list(STAT_COLS.values())
            pstats = pstats.fillna({c: 0 for c in STAT_COLS})
            rows = [(player_map[int(r["personId"])], game_map[int(r["gameId"])],
                     nick_map[r["playerteamName"]], round(float(r["numMinutes"]), 2),
                     *[int(r[c]) for c in STAT_COLS], none_if_nan(r["plusMinusPoints"]))
                    for _, r in pstats.iterrows()]
            execute_values(cur, f"""
                INSERT INTO player_game_stats (player_id, game_id, team_id, minutes,
                                               {", ".join(stat_names)}, plus_minus)
                VALUES %s""", rows, page_size=2000)

            team_cols = ["teamScore" if c == "points" else c for c in STAT_COLS]  # 球隊得分欄位名稱不同
            rows = [(game_map[int(r["gameId"])], team_map[int(r["teamId"])],
                     *[int(r[c]) for c in team_cols],
                     *[None if pd.isna(r[f"q{i}Points"]) else int(r[f"q{i}Points"]) for i in range(1, 5)])
                    for _, r in tstats.iterrows()]
            execute_values(cur, f"""
                INSERT INTO team_game_stats (game_id, team_id, {", ".join(stat_names)},
                                             q1_pts, q2_pts, q3_pts, q4_pts)
                VALUES %s""", rows)
            print(f"   -> 球員數據 {len(pstats)} 筆、球隊數據 {len(tstats)} 筆")

            # ---------- 3. 資料驗證 ----------
            cur.execute("""
                SELECT COUNT(*) FROM team_game_stats t
                JOIN (SELECT game_id, team_id, SUM(pts) AS pts
                      FROM player_game_stats GROUP BY game_id, team_id) p USING (game_id, team_id)
                WHERE p.pts <> t.pts""")
            bad_sum = cur.fetchone()[0]
            cur.execute("""
                SELECT COUNT(*) FROM game g
                JOIN team_game_stats h ON h.game_id = g.game_id AND h.team_id = g.home_team_id
                JOIN team_game_stats a ON a.game_id = g.game_id AND a.team_id = g.away_team_id
                WHERE h.pts <> g.final_score_home OR a.pts <> g.final_score_away""")
            bad_score = cur.fetchone()[0]
            print(f"驗證：球員得分加總 ≠ 球隊得分的場次 {bad_sum} 筆；比分不一致 {bad_score} 筆")
    except Exception:
        print("匯入失敗，資料庫已回復到匯入前的狀態。")
        raise
    finally:
        conn.close()
    print(f"完成！資料庫現在包含 NBA {SEASON} 例行賽的球隊、比賽與球員數據。")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
