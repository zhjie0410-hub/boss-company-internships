"""先预留，再点击。未确认结果和中断记录一直保留，防止重复沟通。"""

from datetime import datetime
import sqlite3
import time


class History:
    def __init__(self, store, original, now=time.time):
        if not original.is_file():
            raise RuntimeError("投递库丢失，请恢复历史数据")
        self.now = now
        self.db = sqlite3.connect(store, timeout=12, uri=True)
        self.db.row_factory = sqlite3.Row
        self.db.execute("ATTACH DATABASE ? AS boss", (original.resolve().as_uri() + "?mode=rw",))
        self.db.execute("SELECT job_id,company_size FROM boss.applied LIMIT 0")
        self.db.execute("SELECT date,sent FROM boss.daily LIMIT 0")
        self.db.executescript(
            """
        CREATE TABLE IF NOT EXISTS contacts(
          jid TEXT PRIMARY KEY, company TEXT, title TEXT, city TEXT, salary TEXT,
          first_time REAL, status TEXT, note TEXT, day TEXT);
        CREATE INDEX IF NOT EXISTS dates ON contacts(first_time);
        CREATE TABLE IF NOT EXISTS scans(
          jid TEXT PRIMARY KEY, company TEXT, title TEXT, city TEXT, salary TEXT,
          score REAL, reason TEXT, last_seen REAL);
        CREATE TABLE IF NOT EXISTS rounds(
          slot INTEGER PRIMARY KEY, started_at REAL);
        """
        )

    def close(self):
        self.db.close()

    def known(self, jid):
        return bool(
            self.db.execute(
                """
         SELECT 1 FROM boss.applied WHERE job_id=?
         UNION ALL SELECT 1 FROM contacts WHERE jid=? AND status NOT IN ('mismatch','login','blocked','quota') LIMIT 1
        """,
                (jid, jid),
            ).fetchone()
        )

    def remember(self, j, reason, already=False):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO scans VALUES(?,?,?,?,?,?,?,?)",
                (
                    j["jid"],
                    j["company"],
                    j["title"],
                    j["city"],
                    j["salary"],
                    j["score"],
                    reason,
                    self.now(),
                ),
            )
            if already and not self.known(j["jid"]):
                self._put(j, "already", reason)

    def start_slot(self):
        ts = self.now()
        local = datetime.fromtimestamp(ts)
        slot = local.toordinal() * 8 + local.hour // 3
        with self.db:
            return (
                self.db.execute("INSERT OR IGNORE INTO rounds VALUES(?,?)", (slot, ts)).rowcount
                == 1
            )

    def _put(self, j, state, note):
        ts = self.now()
        self.db.execute(
            "INSERT OR REPLACE INTO contacts VALUES(?,?,?,?,?,?,?,?,?)",
            (
                j["jid"],
                j["company"],
                j["title"],
                j["city"],
                j["salary"],
                ts,
                state,
                note,
                datetime.fromtimestamp(ts).date().isoformat(),
            ),
        )

    def pending(self):
        return self.db.execute(
            "SELECT count(*) FROM contacts WHERE status in ('pending','uncertain')"
        ).fetchone()[0]

    def today(self):
        d = datetime.fromtimestamp(self.now()).date().isoformat()
        row = self.db.execute("SELECT sent FROM boss.daily WHERE date=?", (d,)).fetchone()
        daily = int(row[0]) if row else 0
        confirmed, pending = self.db.execute(
            """
        SELECT COUNT(CASE WHEN status='sent' THEN 1 END),
               COUNT(CASE WHEN status IN ('pending','uncertain') THEN 1 END)
        FROM contacts WHERE day=?""",
            (d,),
        ).fetchone()
        return max(daily, confirmed), pending

    def remaining(self, per_run, per_day):
        recent = self.db.execute(
            """SELECT COUNT(*) FROM contacts WHERE
            first_time>? AND status IN ('sent','pending','uncertain')""",
            (self.now() - 10800,),
        ).fetchone()[0]
        confirmed, pending = self.today()
        return max(0, min(min(per_run, 5) - recent, min(per_day, 40) - confirmed - pending))

    def reserve(self, j, per_run, per_day):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.known(j["jid"]) or not self.remaining(per_run, per_day):
                return False
            self._put(j, "pending", "点击前已预留。若中断请核实，不自动重试")
            return True

    def finish(self, j, d):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            state = (
                d.status
                if d.status in ("sent", "already", "mismatch", "login", "quota", "blocked")
                else "uncertain"
            )
            changed = self.db.execute(
                "UPDATE contacts SET status=?,note=? WHERE jid=? AND status='pending'",
                (state, d.reason, j["jid"]),
            )
            if changed.rowcount != 1:
                raise RuntimeError("未找到该岗位的投递预留记录")
            if state == "sent":
                day = self.db.execute(
                    "SELECT day FROM contacts WHERE jid=?", (j["jid"],)
                ).fetchone()[0]
                inserted = self.db.execute(
                    """INSERT OR IGNORE INTO boss.applied
                  (job_id,title,salary,company,company_size,applied_at) VALUES(?,?,?,?,?,?)""",
                    (j["jid"], j["title"], j["salary"], j["company"], j["company_size"], day),
                )
                if inserted.rowcount:
                    self.db.execute(
                        """INSERT INTO boss.daily(date,sent) VALUES(?,1)
                                ON CONFLICT(date) DO UPDATE SET sent=sent+1""",
                        (day,),
                    )
