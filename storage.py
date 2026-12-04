import json
import sqlite3
from pathlib import Path

from .config import EmotionConfig, Profile, Relationship
from .emotion import Scope, State, Vector, ZERO

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (id TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL);
INSERT OR IGNORE INTO settings VALUES (1, 0);
CREATE TABLE IF NOT EXISTS panel_config (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS relationships (
    platform TEXT, session TEXT, user TEXT, level INTEGER NOT NULL,
    PRIMARY KEY (platform, session, user)
);
CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY, profile TEXT NOT NULL, platform TEXT NOT NULL, session TEXT NOT NULL,
    user TEXT NOT NULL, time REAL NOT NULL, kind TEXT NOT NULL, pad TEXT NOT NULL,
    short TEXT NOT NULL, mood TEXT NOT NULL, delta TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS samples_scope ON samples(profile, platform, session, user, time, id);
CREATE INDEX IF NOT EXISTS samples_time ON samples(time);
CREATE TABLE IF NOT EXISTS seen (
    profile TEXT, platform TEXT, session TEXT, user TEXT, message TEXT, time REAL NOT NULL,
    PRIMARY KEY (profile, platform, session, user, message)
);
CREATE INDEX IF NOT EXISTS seen_time ON seen(time);
"""


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def revision(self) -> int:
        return self.db.execute("SELECT revision FROM settings WHERE id=1").fetchone()[0]

    def advance_revision(self) -> int:
        with self.db:
            self.db.execute("UPDATE settings SET revision=revision+1 WHERE id=1")
            return self.revision()

    def profile(self, key: str) -> Profile:
        row = self.db.execute("SELECT value FROM profiles WHERE id=?", (key,)).fetchone()
        return Profile.model_validate_json(row[0]) if row else Profile()

    def panel_config(self) -> EmotionConfig | None:
        row = self.db.execute("SELECT value FROM panel_config WHERE id=1").fetchone()
        return EmotionConfig.model_validate_json(row[0]) if row else None

    def relationships(self) -> list[Relationship]:
        return [Relationship(platform=platform, session=session, user=user, level=level)
                for platform, session, user, level in self.db.execute(
                    "SELECT platform, session, user, level FROM relationships ORDER BY platform, session, user")]

    def level(self, scope: Scope) -> int | None:
        row = self.db.execute(
            "SELECT level FROM relationships WHERE platform=? AND session=? AND user=?", scope).fetchone()
        return row[0] if row else None

    def save(self, key: str, profile: Profile, relationships: list[Relationship], revision: int,
             now: float, old_profile: Profile, current: EmotionConfig, updated_config: EmotionConfig | None) -> bool:
        with self.db:
            updated = self.db.execute("UPDATE settings SET revision=revision+1 WHERE id=1 AND revision=?", (revision,))
            if updated.rowcount == 0:
                return False
            if profile.recovery != old_profile.recovery or (updated_config and current.dynamics != updated_config.dynamics):
                self._checkpoint(key, now, old_profile, current.dynamics)
            self.db.execute("INSERT OR REPLACE INTO profiles VALUES (?,?)", (key, profile.model_dump_json()))
            self.db.execute("DELETE FROM relationships")
            self.db.executemany("INSERT INTO relationships VALUES (?,?,?,?)",
                                [(*item.scope, item.level) for item in relationships])
            if updated_config is not None:
                self.db.execute("INSERT OR REPLACE INTO panel_config VALUES (1,?)", (updated_config.model_dump_json(),))
            return True

    def seen(self, key: str, scope: Scope, message: str) -> bool:
        return self.db.execute(
            "SELECT 1 FROM seen WHERE profile=? AND platform=? AND session=? AND user=? AND message=?",
            (key, *scope, message)).fetchone() is not None

    def state(self, key: str, scope: Scope, now: float) -> State:
        row = self.db.execute(
            "SELECT time, short, mood FROM samples WHERE profile=? AND platform=? AND session=? AND user=? "
            "AND kind NOT IN ('schedule','schedule_end') ORDER BY time DESC,id DESC LIMIT 1", (key, *scope)).fetchone()
        return State(row[0], tuple(json.loads(row[1])), tuple(json.loads(row[2]))) if row else State(now)

    def spent(self, key: str, scope: Scope, now: float) -> Vector:
        rows = self.db.execute(
            "SELECT delta FROM samples WHERE profile=? AND platform=? AND session=? AND user=? AND time>? "
            "AND kind NOT IN ('checkpoint','schedule','schedule_end')", (key, *scope, now - 60))
        vectors = [json.loads(row[0]) for row in rows]
        return tuple(sum(map(abs, values)) for values in zip(*vectors)) if vectors else ZERO

    def sample(self, key: str, scope: Scope, state: State, kind: str, pad: Vector, delta: Vector = ZERO) -> None:
        self.db.execute(
            "INSERT INTO samples(profile,platform,session,user,time,kind,pad,short,mood,delta) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (key, *scope, state.updated, kind, *map(json.dumps, (pad, state.short, state.mood, delta))))

    def record(self, key: str, scope: Scope, message: str, received: float, state: State, kind: str,
               pad: Vector, delta: Vector) -> bool:
        with self.db:
            inserted = self.db.execute("INSERT OR IGNORE INTO seen VALUES (?,?,?,?,?,?)",
                                       (key, *scope, message, received))
            if not inserted.rowcount:
                return False
            if delta != ZERO:
                self.sample(key, scope, state, kind, pad, delta)
            return True

    def record_schedule(self, key: str, state: State, kind: str, pad: Vector) -> None:
        with self.db:
            self.sample(key, ("", "", ""), state, kind, pad)

    def checkpoint(self, key: str, now: float, profile: Profile, dynamics) -> None:
        with self.db:
            self._checkpoint(key, now, profile, dynamics)

    def _checkpoint(self, key: str, now: float, profile: Profile, dynamics) -> None:
        scopes = self.db.execute(
            "SELECT DISTINCT platform,session,user FROM samples WHERE profile=? AND platform<>''",
            (key,)).fetchall()
        for scope in scopes:
            state = self.state(key, scope, now).at(now, dynamics, profile)
            self.sample(key, scope, state, "checkpoint", state.pad(profile))

    def history(self, key: str, scope: Scope, since: float, limit: int) -> list[dict]:
        rows = self.db.execute(
            "SELECT time,kind,pad,delta FROM samples WHERE profile=? AND platform=? AND session=? AND user=? "
            "AND time>=? AND kind<>'checkpoint' ORDER BY time DESC,id DESC LIMIT ?", (key, *scope, since, limit))
        return [{"time": stamp, "kind": kind, "pad": json.loads(pad), "delta": json.loads(delta)}
                for stamp, kind, pad, delta in reversed(list(rows))]

    def scopes(self, key: str, since: float) -> list[Scope]:
        return self.db.execute(
            "SELECT platform,session,user FROM samples WHERE profile=? AND time>=? AND platform<>'' "
            "AND kind<>'checkpoint' GROUP BY platform,session,user ORDER BY MAX(time) DESC LIMIT 100",
            (key, since)).fetchall()

    def prune(self, since: float) -> None:
        with self.db:
            self.db.execute("DELETE FROM samples WHERE time<?", (since,))
            self.db.execute("DELETE FROM seen WHERE time<?", (since,))
