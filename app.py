"""NBA 2025-26 賽季數據庫：Flask 網站。

執行：python app.py，然後打開 http://127.0.0.1:5000
"""
import hmac
import secrets
from datetime import date, datetime
from functools import wraps

import psycopg2
import psycopg2.errors
import psycopg2.extras
from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)

from config import (ADMIN_PASSWORD, AUTHOR, DB_CONFIG, DEFAULT_MIN_GP, SEASON,
                    SECRET_KEY)

app = Flask(__name__)
app.secret_key = SECRET_KEY

POSITIONS = ["G", "F", "C", "G-F", "F-C", "G-F-C"]


# ---------------------------------------------------------------------------
# 資料庫工具：每個請求共用一條連線，請求結束自動關閉
# ---------------------------------------------------------------------------
def get_db():
    if "db" not in g:
        g.db = psycopg2.connect(**DB_CONFIG, cursor_factory=psycopg2.extras.RealDictCursor)
        g.db.autocommit = True  # 每條 SQL 自成一個交易
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def query(sql, params=(), one=False):
    with get_db().cursor() as cur:
        cur.execute(sql, params or None)  # 沒有參數時不解析 %，避免 LIKE '%' 出錯
        rows = cur.fetchall()
    if one:
        return rows[0] if rows else None
    return rows


def execute(sql, params=()):
    with get_db().cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone() if cur.description else None


# ---------------------------------------------------------------------------
# 安全性：管理員登入、CSRF 防護
# ---------------------------------------------------------------------------
def is_admin():
    return session.get("role") == "admin"


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_admin():
            flash("請先以管理員身分登入。", "error")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


@app.before_request
def check_csrf():
    if request.method == "POST":
        expected = session.get("_csrf")
        sent = request.form.get("_csrf", "")
        if not expected or not hmac.compare_digest(sent, expected):
            abort(400, "表單已過期，請重新整理頁面再試一次。")


@app.context_processor
def inject_globals():
    try:
        latest = query("SELECT MAX(game_date) AS d FROM game", one=True)["d"]
    except psycopg2.Error:
        latest = None
    return {
        "season": SEASON,
        "author": AUTHOR,
        "is_admin": is_admin(),
        "csrf_token": csrf_token,
        "data_through": latest,
    }


# ---------------------------------------------------------------------------
# 顯示用的格式化
# ---------------------------------------------------------------------------
@app.template_filter("num")
def fmt_num(v, digits=1):
    return "—" if v is None else f"{float(v):.{digits}f}"


@app.template_filter("height")
def fmt_height(cm):
    if cm is None:
        return "—"
    inches = round(cm / 2.54)
    return f"{cm} cm（{inches // 12}′{inches % 12}″）"


@app.template_filter("weight")
def fmt_weight(kg):
    return "—" if kg is None else f"{kg} kg"


@app.template_filter("date_zh")
def fmt_date(d):
    if d is None:
        return "—"
    weekday = "一二三四五六日"[d.weekday()]
    return f"{d.year}/{d.month:02d}/{d.day:02d}（{weekday}）"


def full_name(row):
    return f"{row['first_name']} {row['last_name']}".strip()


app.jinja_env.globals["full_name"] = full_name


def age_on(birth, today=None):
    if birth is None:
        return None
    today = today or date.today()
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


# ---------------------------------------------------------------------------
# 首頁：球員排行榜 + 搜尋
# ---------------------------------------------------------------------------
SORTS = {
    "ppg": "得分", "rpg": "籃板", "apg": "助攻", "spg": "抄截",
    "bpg": "阻攻", "eff": "效率值", "mpg": "上場時間",
}


@app.route("/")
def index():
    search = request.args.get("search", "").strip()
    sort = request.args.get("sort", "ppg")
    if sort not in SORTS:
        sort = "ppg"
    min_gp = request.args.get("min_gp", type=int)
    if min_gp is None:
        min_gp = 0 if search else DEFAULT_MIN_GP

    where, params = ["gp >= %s"], [min_gp]
    if search:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(first_name ILIKE %s OR last_name ILIKE %s OR first_name || ' ' || last_name ILIKE %s)")
        params += [pattern, pattern, pattern]
    params.append(100 if search else 50)

    # sort 只會是 SORTS 裡的欄位名稱，所以可以安全地放進 SQL
    players = query(f"""
        SELECT player_id, first_name, last_name, position, team_id, team,
               gp, mpg, ppg, rpg, apg, spg, bpg, eff
        FROM player_season
        WHERE {" AND ".join(where)}
        ORDER BY {sort} DESC NULLS LAST, ppg DESC NULLS LAST, player_id
        LIMIT %s
    """, params)

    return render_template("index.html", players=players, search=search, sort=sort,
                           sorts=SORTS, min_gp=min_gp)


# ---------------------------------------------------------------------------
# 球員個人頁：基本資料 + 本季平均 + 逐場紀錄
# ---------------------------------------------------------------------------
GAME_LOG_SQL = """
    SELECT g.game_id, g.game_date, g.game_label,
           t.abbreviation AS team,
           (g.home_team_id = s.team_id) AS is_home,
           opp.team_id AS opp_id, opp.abbreviation AS opp,
           CASE WHEN g.home_team_id = s.team_id THEN g.final_score_home ELSE g.final_score_away END AS team_score,
           CASE WHEN g.home_team_id = s.team_id THEN g.final_score_away ELSE g.final_score_home END AS opp_score,
           s.minutes, s.pts, s.reb, s.ast, s.stl, s.blk, s.tov, s.pf,
           s.fgm, s.fga, s.tpm, s.tpa, s.ftm, s.fta, s.plus_minus
    FROM player_game_stats s
    JOIN game g   ON g.game_id = s.game_id
    JOIN team t   ON t.team_id = s.team_id
    JOIN team opp ON opp.team_id = CASE WHEN g.home_team_id = s.team_id
                                        THEN g.away_team_id ELSE g.home_team_id END
    WHERE s.player_id = %s
    ORDER BY g.game_date DESC, g.game_id DESC
"""


@app.route("/player/<int:player_id>")
def player_detail(player_id):
    player = query("SELECT * FROM player_season WHERE player_id = %s", (player_id,), one=True)
    if not player:
        abort(404)
    games = query(GAME_LOG_SQL, (player_id,))
    teams_played = list(dict.fromkeys(gm["team"] for gm in reversed(games)))  # 依時間順序，處理季中交易
    return render_template("player_detail.html", p=player, games=games,
                           age=age_on(player["birth_date"]), teams_played=teams_played)


# ---------------------------------------------------------------------------
# 球員比較
# ---------------------------------------------------------------------------
PLAYER_COMPARE_ROWS = [
    ("gp", "出賽場次", True), ("mpg", "上場時間", True), ("ppg", "得分", True),
    ("rpg", "籃板", True), ("apg", "助攻", True), ("spg", "抄截", True),
    ("bpg", "阻攻", True), ("tpg", "失誤", False), ("fg_pct", "投籃命中率 %", True),
    ("fg3_pct", "三分命中率 %", True), ("ft_pct", "罰球命中率 %", True), ("eff", "效率值 EFF", True),
]


def better(a, b, higher_is_better):
    """回傳 'a'、'b' 或 None，表示哪一邊數字比較好。"""
    if a is None or b is None or a == b:
        return None
    return "a" if (a > b) == higher_is_better else "b"


@app.route("/compare")
def compare():
    all_players = query("""
        SELECT player_id, first_name, last_name, team FROM player_season
        WHERE gp > 0 ORDER BY first_name, last_name
    """)
    p1_id = request.args.get("p1", type=int)
    p2_id = request.args.get("p2", type=int)
    p1 = query("SELECT * FROM player_season WHERE player_id = %s", (p1_id,), one=True) if p1_id else None
    p2 = query("SELECT * FROM player_season WHERE player_id = %s", (p2_id,), one=True) if p2_id else None

    rows = []
    if p1 and p2:
        for key, label, hib in PLAYER_COMPARE_ROWS:
            rows.append({"label": label, "a": p1[key], "b": p2[key],
                         "digits": 0 if key == "gp" else 1,
                         # 出賽場次、上場時間只列出，不判斷好壞
                         "better": better(p1[key], p2[key], hib) if key not in ("gp", "mpg") else None})
    return render_template("compare.html", all_players=all_players, p1=p1, p2=p2,
                           p1_id=p1_id, p2_id=p2_id, rows=rows)


# ---------------------------------------------------------------------------
# 球隊：戰績排名、球隊頁、球隊比較
# ---------------------------------------------------------------------------
def standings():
    rows = query("SELECT * FROM team_record ORDER BY conference, team_id")
    result = {"East": [], "West": []}
    for r in rows:
        r["pct"] = r["wins"] / r["gp"] if r["gp"] else 0
        result[r["conference"]].append(r)
    for conf, teams in result.items():
        teams.sort(key=lambda r: (-r["pct"], -r["wins"], r["abbreviation"]))
        if teams:
            leader = teams[0]
            for t in teams:
                t["gb"] = ((leader["wins"] - t["wins"]) + (t["losses"] - leader["losses"])) / 2
    return result


@app.route("/teams")
def teams():
    return render_template("teams.html", standings=standings())


TEAM_STATS_SQL = """
    SELECT COUNT(*) AS gp,
           ROUND(AVG(s.pts), 1) AS ppg,
           ROUND(AVG(o.pts), 1) AS opp_ppg,
           ROUND(AVG(s.pts - o.pts), 1) AS diff,
           ROUND(AVG(s.reb), 1) AS rpg,
           ROUND(AVG(s.ast), 1) AS apg,
           ROUND(AVG(s.stl), 1) AS spg,
           ROUND(AVG(s.blk), 1) AS bpg,
           ROUND(AVG(s.tov), 1) AS tpg,
           ROUND(100.0 * SUM(s.fgm) / NULLIF(SUM(s.fga), 0), 1) AS fg_pct,
           ROUND(100.0 * SUM(s.tpm) / NULLIF(SUM(s.tpa), 0), 1) AS fg3_pct,
           ROUND(100.0 * SUM(s.ftm) / NULLIF(SUM(s.fta), 0), 1) AS ft_pct
    FROM team_game_stats s
    JOIN team_game_stats o ON o.game_id = s.game_id AND o.team_id <> s.team_id
    WHERE s.team_id = %s
"""

TEAM_GAMES_SQL = """
    SELECT g.game_id, g.game_date, g.game_label,
           (g.home_team_id = %(tid)s) AS is_home,
           opp.team_id AS opp_id, opp.abbreviation AS opp, opp.team_name AS opp_name,
           CASE WHEN g.home_team_id = %(tid)s THEN g.final_score_home ELSE g.final_score_away END AS team_score,
           CASE WHEN g.home_team_id = %(tid)s THEN g.final_score_away ELSE g.final_score_home END AS opp_score
    FROM game g
    JOIN team opp ON opp.team_id = CASE WHEN g.home_team_id = %(tid)s
                                        THEN g.away_team_id ELSE g.home_team_id END
    WHERE %(tid)s IN (g.home_team_id, g.away_team_id)
      {extra}
    ORDER BY g.game_date DESC, g.game_id DESC
"""


@app.route("/team/<int:team_id>")
def team_detail(team_id):
    team = query("SELECT r.*, t.city FROM team_record r JOIN team t USING (team_id) WHERE team_id = %s",
                 (team_id,), one=True)
    if not team:
        abort(404)
    stats = query(TEAM_STATS_SQL, (team_id,), one=True)
    roster = query("""
        SELECT p.player_id, p.first_name, p.last_name, p.position,
               COUNT(*) AS gp,
               ROUND(AVG(s.minutes), 1) AS mpg,
               ROUND(AVG(s.pts), 1) AS ppg,
               ROUND(AVG(s.reb), 1) AS rpg,
               ROUND(AVG(s.ast), 1) AS apg,
               ROUND(100.0 * SUM(s.fgm) / NULLIF(SUM(s.fga), 0), 1) AS fg_pct
        FROM player_game_stats s
        JOIN player p ON p.player_id = s.player_id
        WHERE s.team_id = %s
        GROUP BY p.player_id
        ORDER BY ppg DESC, mpg DESC
    """, (team_id,))
    games = query(TEAM_GAMES_SQL.format(extra=""), {"tid": team_id})
    return render_template("team_detail.html", team=team, stats=stats, roster=roster, games=games)


TEAM_COMPARE_ROWS = [
    ("ppg", "場均得分", True), ("opp_ppg", "場均失分", False), ("diff", "場均淨勝分", True),
    ("rpg", "籃板", True), ("apg", "助攻", True), ("spg", "抄截", True), ("bpg", "阻攻", True),
    ("tpg", "失誤", False), ("fg_pct", "投籃命中率 %", True), ("fg3_pct", "三分命中率 %", True),
    ("ft_pct", "罰球命中率 %", True),
]


@app.route("/compare_teams")
def compare_teams():
    all_teams = query("SELECT team_id, abbreviation, team_name FROM team ORDER BY team_name")
    t1_id = request.args.get("t1", type=int)
    t2_id = request.args.get("t2", type=int)
    t1 = t2 = None
    rows, h2h = [], []
    if t1_id and t2_id:
        t1 = query("SELECT * FROM team_record WHERE team_id = %s", (t1_id,), one=True)
        t2 = query("SELECT * FROM team_record WHERE team_id = %s", (t2_id,), one=True)
    if t1 and t2 and t1_id != t2_id:
        s1 = query(TEAM_STATS_SQL, (t1_id,), one=True)
        s2 = query(TEAM_STATS_SQL, (t2_id,), one=True)
        win_pct = lambda t: round(100 * t["wins"] / t["gp"], 1) if t["gp"] else None
        rows.append({"label": "戰績", "a": f"{t1['wins']} 勝 {t1['losses']} 敗",
                     "b": f"{t2['wins']} 勝 {t2['losses']} 敗",
                     "better": better(win_pct(t1), win_pct(t2), True), "text": True})
        for key, label, hib in TEAM_COMPARE_ROWS:
            rows.append({"label": label, "a": s1[key], "b": s2[key], "digits": 1,
                         "better": better(s1[key], s2[key], hib)})
        h2h = query(TEAM_GAMES_SQL.format(extra="AND %(opp)s IN (g.home_team_id, g.away_team_id)"),
                    {"tid": t1_id, "opp": t2_id})
    elif t1_id and t1_id == t2_id:
        flash("請選擇兩支不同的球隊。", "error")
        t1 = t2 = None
    return render_template("compare_teams.html", all_teams=all_teams, t1=t1, t2=t2,
                           t1_id=t1_id, t2_id=t2_id, rows=rows, h2h=h2h)


# ---------------------------------------------------------------------------
# 賽程與比分：依日期、球隊查詢
# ---------------------------------------------------------------------------
@app.route("/games")
def games():
    selected_date = request.args.get("date", "").strip()
    team_id = request.args.get("team", type=int)
    bounds = query("SELECT MIN(game_date) AS lo, MAX(game_date) AS hi FROM game", one=True)
    all_teams = query("SELECT team_id, abbreviation, team_name FROM team ORDER BY team_name")

    where, params, warning, bad_format = [], [], None, False
    if selected_date:
        try:
            picked = datetime.strptime(selected_date, "%Y-%m-%d").date()
        except ValueError:
            warning, bad_format = "日期格式不正確，請用日曆選擇日期。", True
        else:
            if bounds["lo"] and not bounds["lo"] <= picked <= bounds["hi"]:
                warning = f"資料庫只有 {bounds['lo']} 到 {bounds['hi']} 的比賽，請重新選擇。"
            where.append("g.game_date = %s")
            params.append(picked)
    if team_id:
        where.append("%s IN (g.home_team_id, g.away_team_id)")
        params.append(team_id)

    limited = not where
    rows = query(f"""
        SELECT g.game_id, g.game_date, g.game_label,
               ht.team_id AS home_id, ht.abbreviation AS home, ht.team_name AS home_name, g.final_score_home,
               at.team_id AS away_id, at.abbreviation AS away, at.team_name AS away_name, g.final_score_away
        FROM game g
        JOIN team ht ON ht.team_id = g.home_team_id
        JOIN team at ON at.team_id = g.away_team_id
        {"WHERE " + " AND ".join(where) if where else ""}
        ORDER BY g.game_date DESC, g.game_id DESC
        {"LIMIT 50" if limited else ""}
    """, params) if not bad_format else []

    # 依日期分組顯示
    days = {}
    for r in rows:
        days.setdefault(r["game_date"], []).append(r)
    return render_template("games.html", days=days, selected_date=selected_date, team_id=team_id,
                           all_teams=all_teams, bounds=bounds, warning=warning, limited=limited,
                           total=len(rows))


@app.route("/game/<int:game_id>")
def game_detail(game_id):
    game = query("""
        SELECT g.*, ht.abbreviation AS home, ht.team_name AS home_name,
               at.abbreviation AS away, at.team_name AS away_name
        FROM game g
        JOIN team ht ON ht.team_id = g.home_team_id
        JOIN team at ON at.team_id = g.away_team_id
        WHERE g.game_id = %s
    """, (game_id,), one=True)
    if not game:
        abort(404)

    totals = {r["team_id"]: r for r in query(
        "SELECT * FROM team_game_stats WHERE game_id = %s", (game_id,))}
    for t in totals.values():
        quarters = [t[f"q{i}_pts"] for i in range(1, 5)]
        t["quarters"] = quarters
        t["ot"] = t["pts"] - sum(q or 0 for q in quarters) if all(q is not None for q in quarters) else None

    box_sql = """
        SELECT p.player_id, p.first_name, p.last_name, p.position, s.*
        FROM player_game_stats s
        JOIN player p ON p.player_id = s.player_id
        WHERE s.game_id = %s AND s.team_id = %s
        ORDER BY s.minutes DESC
    """
    sides = []
    for side in ("away", "home"):
        tid = game[f"{side}_team_id"]
        sides.append({
            "team_id": tid, "abbr": game[side], "name": game[f"{side}_name"],
            "label": "客隊" if side == "away" else "主隊",
            "players": query(box_sql, (game_id, tid)),
            "totals": totals.get(tid),
        })
    has_ot = any(t["ot"] for t in totals.values())
    return render_template("game_detail.html", game=game, sides=sides, has_ot=has_ot)


# ---------------------------------------------------------------------------
# 管理員：登入／登出、新增／修改／刪除球員
# ---------------------------------------------------------------------------
@app.route("/login", methods=["GET", "POST"])
def login():
    next_url = request.values.get("next", "")
    if not next_url.startswith("/") or next_url.startswith("//"):
        next_url = url_for("index")
    if request.method == "POST":
        if hmac.compare_digest(request.form.get("password", ""), ADMIN_PASSWORD):
            session["role"] = "admin"
            flash("已登入管理員模式。", "success")
            return redirect(next_url)
        flash("密碼錯誤。", "error")
    return render_template("login.html", next_url=next_url)


@app.route("/logout", methods=["POST"])
def logout():
    session.pop("role", None)
    flash("已登出管理員模式。", "success")
    return redirect(url_for("index"))


def read_player_form():
    """讀取並檢查表單，回傳 (資料, 錯誤訊息列表)。"""
    f = request.form
    data = {
        "first_name": f.get("first_name", "").strip(),
        "last_name": f.get("last_name", "").strip(),
        "position": f.get("position") or None,
        "height_cm": f.get("height_cm", "").strip() or None,
        "weight_kg": f.get("weight_kg", "").strip() or None,
        "birth_date": f.get("birth_date", "").strip() or None,
        "country": f.get("country", "").strip() or None,
    }
    errors = []
    if not data["first_name"]:
        errors.append("名字（First name）必填。")
    if data["position"] and data["position"] not in POSITIONS:
        errors.append("位置不正確。")
    for key, label, lo, hi in (("height_cm", "身高", 150, 240), ("weight_kg", "體重", 50, 180)):
        if data[key] is not None:
            try:
                data[key] = int(data[key])
                if not lo <= data[key] <= hi:
                    raise ValueError
            except ValueError:
                errors.append(f"{label}必須是 {lo} 到 {hi} 之間的整數。")
    if data["birth_date"]:
        try:
            data["birth_date"] = datetime.strptime(data["birth_date"], "%Y-%m-%d").date()
        except ValueError:
            errors.append("生日格式不正確。")
    return data, errors


@app.route("/admin/player/new", methods=["GET", "POST"])
@admin_required
def create():
    data, errors = {}, []
    if request.method == "POST":
        data, errors = read_player_form()
        if not errors:
            row = execute("""
                INSERT INTO player (first_name, last_name, position, height_cm, weight_kg, birth_date, country)
                VALUES (%(first_name)s, %(last_name)s, %(position)s, %(height_cm)s, %(weight_kg)s,
                        %(birth_date)s, %(country)s)
                RETURNING player_id
            """, data)
            flash(f"已新增球員 {data['first_name']} {data['last_name']}。", "success")
            return redirect(url_for("player_detail", player_id=row["player_id"]))
    return render_template("player_form.html", data=data, errors=errors, positions=POSITIONS, mode="create")


@app.route("/admin/player/<int:player_id>/edit", methods=["GET", "POST"])
@admin_required
def update(player_id):
    player = query("SELECT * FROM player WHERE player_id = %s", (player_id,), one=True)
    if not player:
        abort(404)
    data, errors = player, []
    if request.method == "POST":
        data, errors = read_player_form()
        if not errors:
            execute("""
                UPDATE player
                SET first_name = %(first_name)s, last_name = %(last_name)s, position = %(position)s,
                    height_cm = %(height_cm)s, weight_kg = %(weight_kg)s,
                    birth_date = %(birth_date)s, country = %(country)s
                WHERE player_id = %(player_id)s
            """, {**data, "player_id": player_id})
            flash("球員資料已更新。", "success")
            return redirect(url_for("player_detail", player_id=player_id))
        data["player_id"] = player_id
    return render_template("player_form.html", data=data, errors=errors, positions=POSITIONS, mode="update")


@app.route("/admin/player/<int:player_id>/delete", methods=["POST"])
@admin_required
def delete(player_id):
    # player_game_stats 設定了 ON DELETE CASCADE，球員的單場數據會一起刪除
    row = execute("DELETE FROM player WHERE player_id = %s RETURNING first_name, last_name", (player_id,))
    if row:
        flash(f"已刪除球員 {row['first_name']} {row['last_name']} 及其所有比賽數據。", "success")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# 錯誤頁面
# ---------------------------------------------------------------------------
@app.errorhandler(404)
def not_found(_e):
    return render_template("error.html", code=404, message="找不到這個頁面。"), 404


@app.errorhandler(400)
def bad_request(e):
    return render_template("error.html", code=400, message=e.description), 400


if __name__ == "__main__":
    app.run(debug=True)
