-- =====================================================================
-- NBA 2025-26 賽季數據庫：資料表結構（SQLite）
-- import_csv.py 會自動執行本檔，重新建立 nba.db 裡的所有資料表
-- =====================================================================

DROP VIEW  IF EXISTS player_season;
DROP VIEW  IF EXISTS team_record;
DROP TABLE IF EXISTS player_game_stats;
DROP TABLE IF EXISTS team_game_stats;
DROP TABLE IF EXISTS game;
DROP TABLE IF EXISTS player;
DROP TABLE IF EXISTS team;

-- ---------------------------------------------------------------------
-- 球隊：30 支 NBA 球隊
-- ---------------------------------------------------------------------
CREATE TABLE team (
    team_id        INTEGER PRIMARY KEY,                  -- 自動編號
    source_team_id INTEGER     NOT NULL UNIQUE,          -- NBA 官方 teamId（匯入時對照用）
    team_name      VARCHAR(50) NOT NULL,                 -- 全名，例如 Los Angeles Lakers
    nickname       VARCHAR(30) NOT NULL UNIQUE,          -- 隊名，例如 Lakers
    abbreviation   CHAR(3)     NOT NULL UNIQUE,          -- 三碼縮寫，例如 LAL
    city           VARCHAR(30) NOT NULL,
    conference     VARCHAR(4)  NOT NULL CHECK (conference IN ('East', 'West'))
);

-- ---------------------------------------------------------------------
-- 球員：本季（2025-26 例行賽）至少上場 1 次的球員
-- ---------------------------------------------------------------------
CREATE TABLE player (
    player_id        INTEGER PRIMARY KEY,
    source_person_id INTEGER UNIQUE,                     -- NBA 官方 personId；管理員新增的球員為 NULL
    first_name       VARCHAR(50) NOT NULL,
    last_name        VARCHAR(50) NOT NULL DEFAULT '',
    position         VARCHAR(10),                        -- G / F / C / G-F / F-C ...
    height_cm        SMALLINT CHECK (height_cm BETWEEN 150 AND 240),
    weight_kg        SMALLINT CHECK (weight_kg BETWEEN 50 AND 180),
    birth_date       DATE,                               -- 存成 YYYY-MM-DD 文字
    country          VARCHAR(50)
);
CREATE INDEX idx_player_last_name ON player (last_name);

-- ---------------------------------------------------------------------
-- 比賽：2025-26 例行賽（不含季前賽、NBA 盃冠軍賽）
-- ---------------------------------------------------------------------
CREATE TABLE game (
    game_id          INTEGER PRIMARY KEY,
    source_game_id   INTEGER    NOT NULL UNIQUE,         -- NBA 官方 gameId
    season           VARCHAR(7) NOT NULL DEFAULT '2025-26',
    game_date        DATE       NOT NULL,
    home_team_id     INTEGER    NOT NULL REFERENCES team (team_id),
    away_team_id     INTEGER    NOT NULL REFERENCES team (team_id),
    final_score_home SMALLINT   CHECK (final_score_home >= 0),
    final_score_away SMALLINT   CHECK (final_score_away >= 0),
    game_label       VARCHAR(40),                        -- 例如「NBA 盃 西區 B 組」
    CHECK (home_team_id <> away_team_id)
);
CREATE INDEX idx_game_date ON game (game_date);
CREATE INDEX idx_game_home ON game (home_team_id);
CREATE INDEX idx_game_away ON game (away_team_id);

-- ---------------------------------------------------------------------
-- 球員單場數據（box score）：只存有上場的紀錄
-- ---------------------------------------------------------------------
CREATE TABLE player_game_stats (
    stat_id    INTEGER PRIMARY KEY,
    player_id  INTEGER NOT NULL REFERENCES player (player_id) ON DELETE CASCADE,
    game_id    INTEGER NOT NULL REFERENCES game (game_id)     ON DELETE CASCADE,
    team_id    INTEGER NOT NULL REFERENCES team (team_id),   -- 該場代表的球隊（可處理季中交易）
    minutes    REAL     NOT NULL CHECK (minutes > 0),
    pts        SMALLINT NOT NULL DEFAULT 0 CHECK (pts  >= 0),
    reb        SMALLINT NOT NULL DEFAULT 0 CHECK (reb  >= 0),
    oreb       SMALLINT NOT NULL DEFAULT 0 CHECK (oreb >= 0),
    dreb       SMALLINT NOT NULL DEFAULT 0 CHECK (dreb >= 0),
    ast        SMALLINT NOT NULL DEFAULT 0 CHECK (ast  >= 0),
    stl        SMALLINT NOT NULL DEFAULT 0 CHECK (stl  >= 0),
    blk        SMALLINT NOT NULL DEFAULT 0 CHECK (blk  >= 0),
    tov        SMALLINT NOT NULL DEFAULT 0 CHECK (tov  >= 0),
    pf         SMALLINT NOT NULL DEFAULT 0 CHECK (pf BETWEEN 0 AND 6),
    fgm        SMALLINT NOT NULL DEFAULT 0,
    fga        SMALLINT NOT NULL DEFAULT 0,
    tpm        SMALLINT NOT NULL DEFAULT 0,
    tpa        SMALLINT NOT NULL DEFAULT 0,
    ftm        SMALLINT NOT NULL DEFAULT 0,
    fta        SMALLINT NOT NULL DEFAULT 0,
    plus_minus SMALLINT,
    UNIQUE (player_id, game_id),                         -- 同一球員同一場只能有一筆
    CHECK (fgm BETWEEN 0 AND fga),
    CHECK (tpm BETWEEN 0 AND tpa),
    CHECK (ftm BETWEEN 0 AND fta),
    CHECK (tpm <= fgm),
    CHECK (reb = oreb + dreb)
);
CREATE INDEX idx_pgs_game ON player_game_stats (game_id);
CREATE INDEX idx_pgs_team ON player_game_stats (team_id);

-- ---------------------------------------------------------------------
-- 球隊單場數據：每場 2 筆（主、客隊），含四節得分
-- ---------------------------------------------------------------------
CREATE TABLE team_game_stats (
    stat_id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES game (game_id) ON DELETE CASCADE,
    team_id INTEGER NOT NULL REFERENCES team (team_id),
    pts     SMALLINT NOT NULL CHECK (pts >= 0),
    reb     SMALLINT NOT NULL,
    oreb    SMALLINT NOT NULL,
    dreb    SMALLINT NOT NULL,
    ast     SMALLINT NOT NULL,
    stl     SMALLINT NOT NULL,
    blk     SMALLINT NOT NULL,
    tov     SMALLINT NOT NULL,
    pf      SMALLINT NOT NULL,
    fgm     SMALLINT NOT NULL,
    fga     SMALLINT NOT NULL,
    tpm     SMALLINT NOT NULL,
    tpa     SMALLINT NOT NULL,
    ftm     SMALLINT NOT NULL,
    fta     SMALLINT NOT NULL,
    q1_pts  SMALLINT,
    q2_pts  SMALLINT,
    q3_pts  SMALLINT,
    q4_pts  SMALLINT,
    UNIQUE (game_id, team_id),
    CHECK (fgm BETWEEN 0 AND fga),
    CHECK (tpm BETWEEN 0 AND tpa),
    CHECK (ftm BETWEEN 0 AND fta)
);
CREATE INDEX idx_tgs_team ON team_game_stats (team_id);

-- =====================================================================
-- VIEW：球隊戰績（由 game 表的比分即時計算，不另外存勝敗場數）
-- =====================================================================
CREATE VIEW team_record AS
SELECT
    t.team_id,
    t.abbreviation,
    t.team_name,
    t.nickname,
    t.conference,
    COUNT(g.game_id) AS gp,
    SUM(CASE WHEN (g.home_team_id = t.team_id AND g.final_score_home > g.final_score_away)
                OR (g.away_team_id = t.team_id AND g.final_score_away > g.final_score_home)
             THEN 1 ELSE 0 END) AS wins,
    SUM(CASE WHEN (g.home_team_id = t.team_id AND g.final_score_home < g.final_score_away)
                OR (g.away_team_id = t.team_id AND g.final_score_away < g.final_score_home)
             THEN 1 ELSE 0 END) AS losses,
    SUM(CASE WHEN g.home_team_id = t.team_id AND g.final_score_home > g.final_score_away THEN 1 ELSE 0 END) AS home_wins,
    SUM(CASE WHEN g.home_team_id = t.team_id AND g.final_score_home < g.final_score_away THEN 1 ELSE 0 END) AS home_losses,
    SUM(CASE WHEN g.away_team_id = t.team_id AND g.final_score_away > g.final_score_home THEN 1 ELSE 0 END) AS away_wins,
    SUM(CASE WHEN g.away_team_id = t.team_id AND g.final_score_away < g.final_score_home THEN 1 ELSE 0 END) AS away_losses
FROM team t
LEFT JOIN game g
       ON t.team_id IN (g.home_team_id, g.away_team_id)
      AND g.final_score_home IS NOT NULL
GROUP BY t.team_id;

-- =====================================================================
-- VIEW：球員本季平均（只計有上場的場次）
-- 效率值 EFF = PTS + REB + AST + STL + BLK − 未進投籃 − 未進罰球 − TOV
-- 目前所屬球隊 = 最近一場比賽代表的球隊（可處理季中交易）
-- =====================================================================
CREATE VIEW player_season AS
SELECT a.*, ct.abbreviation AS team
FROM (
    SELECT
        p.player_id,
        p.first_name,
        p.last_name,
        p.position,
        p.height_cm,
        p.weight_kg,
        p.birth_date,
        p.country,
        (SELECT s2.team_id
           FROM player_game_stats s2
           JOIN game g2 ON g2.game_id = s2.game_id
          WHERE s2.player_id = p.player_id
          ORDER BY g2.game_date DESC, g2.game_id DESC
          LIMIT 1)                  AS team_id,
        COUNT(s.stat_id)            AS gp,
        ROUND(AVG(s.minutes), 1)    AS mpg,
        ROUND(AVG(s.pts), 1)        AS ppg,
        ROUND(AVG(s.reb), 1)        AS rpg,
        ROUND(AVG(s.ast), 1)        AS apg,
        ROUND(AVG(s.stl), 1)        AS spg,
        ROUND(AVG(s.blk), 1)        AS bpg,
        ROUND(AVG(s.tov), 1)        AS tpg,
        ROUND(AVG(s.pts + s.reb + s.ast + s.stl + s.blk
                  - (s.fga - s.fgm) - (s.fta - s.ftm) - s.tov), 1) AS eff,
        ROUND(100.0 * SUM(s.fgm) / NULLIF(SUM(s.fga), 0), 1) AS fg_pct,
        ROUND(100.0 * SUM(s.tpm) / NULLIF(SUM(s.tpa), 0), 1) AS fg3_pct,
        ROUND(100.0 * SUM(s.ftm) / NULLIF(SUM(s.fta), 0), 1) AS ft_pct
    FROM player p
    LEFT JOIN player_game_stats s ON s.player_id = p.player_id
    GROUP BY p.player_id
) a
LEFT JOIN team ct ON ct.team_id = a.team_id;
