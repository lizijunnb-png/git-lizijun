"""MySQL 数据层：学习档案存储（班级/科目/学生三维）。

轻量方案：pymysql 连接池 + 原生 SQL，不引入 ORM。
库表在首次访问时自动创建（CREATE IF NOT EXISTS），无迁移负担。
环境变量：HW_MYSQL_HOST/HW_MYSQL_PORT/HW_MYSQL_USER/HW_MYSQL_PASSWORD
"""
import logging
import os
import threading
from contextlib import contextmanager

import pymysql
from pymysql.cursors import DictCursor

logger = logging.getLogger("homework-grader")

_DB_NAME = "hw_archive"
_POOL: list = []
_POOL_LOCK = threading.Lock()
_POOL_MAX = 4

_SCHEMA = """
CREATE TABLE IF NOT EXISTS classes (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(64) NOT NULL UNIQUE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS students (
    id INT AUTO_INCREMENT PRIMARY KEY,
    class_id INT NOT NULL,
    name VARCHAR(64) NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_class_student (class_id, name),
    FOREIGN KEY (class_id) REFERENCES classes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS grade_records (
    id INT AUTO_INCREMENT PRIMARY KEY,
    student_id INT NULL,
    class_id INT NULL,
    subject VARCHAR(32) NOT NULL DEFAULT '',
    batch_name VARCHAR(128) NOT NULL DEFAULT '',
    total_problems INT NOT NULL DEFAULT 0,
    wrong_problems INT NOT NULL DEFAULT 0,
    score FLOAT NOT NULL DEFAULT 0,
    overall TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_student (student_id),
    INDEX idx_class (class_id),
    INDEX idx_subject (subject),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE SET NULL,
    FOREIGN KEY (class_id) REFERENCES classes(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS grade_items (
    id INT AUTO_INCREMENT PRIMARY KEY,
    record_id INT NOT NULL,
    problem_no VARCHAR(32) NOT NULL DEFAULT '',
    correct TINYINT(1) NOT NULL DEFAULT 1,
    tag VARCHAR(32) NOT NULL DEFAULT '',
    comment VARCHAR(255) NOT NULL DEFAULT '',
    INDEX idx_record (record_id),
    INDEX idx_tag (tag),
    FOREIGN KEY (record_id) REFERENCES grade_records(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS advice_cache (
    id INT AUTO_INCREMENT PRIMARY KEY,
    cache_key VARCHAR(191) NOT NULL UNIQUE,
    content MEDIUMTEXT,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS lesson_plans (
    id INT AUTO_INCREMENT PRIMARY KEY,
    mode VARCHAR(16) NOT NULL DEFAULT 'prompt',
    subject VARCHAR(32) NOT NULL DEFAULT '',
    grade VARCHAR(32) NOT NULL DEFAULT '',
    topic VARCHAR(255) NOT NULL DEFAULT '',
    duration INT NOT NULL DEFAULT 40,
    ref_class_id INT NULL,
    ref_student_id INT NULL,
    extra_req VARCHAR(255) NOT NULL DEFAULT '',
    content MEDIUMTEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS copilot_history (
    id INT AUTO_INCREMENT PRIMARY KEY,
    scenario VARCHAR(48) NOT NULL DEFAULT '',
    title VARCHAR(255) NOT NULL DEFAULT '',
    inputs MEDIUMTEXT,
    output MEDIUMTEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_scenario (scenario)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS student_mastery (
    id INT AUTO_INCREMENT PRIMARY KEY,
    student_id INT NULL,
    class_id INT NULL,
    subject VARCHAR(32) NOT NULL DEFAULT '',
    kp_name VARCHAR(128) NOT NULL DEFAULT '',
    level TINYINT NOT NULL DEFAULT 1,
    source VARCHAR(16) NOT NULL DEFAULT 'manual',
    note VARCHAR(255) NOT NULL DEFAULT '',
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uq_stu_kp (student_id, subject, kp_name),
    INDEX idx_class_kp (class_id, subject, kp_name),
    FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS kb_docs (
    id INT AUTO_INCREMENT PRIMARY KEY,
    title VARCHAR(128) NOT NULL DEFAULT '',
    subject VARCHAR(32) NOT NULL DEFAULT '',
    grade VARCHAR(32) NOT NULL DEFAULT '',
    filename VARCHAR(255) NOT NULL DEFAULT '',
    chunk_cnt INT NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'ok',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS mistake_variants (
    id INT AUTO_INCREMENT PRIMARY KEY,
    item_id INT NOT NULL,
    content MEDIUMTEXT,
    model VARCHAR(64) NOT NULL DEFAULT '',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_item (item_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS essay_records (
    id INT AUTO_INCREMENT PRIMARY KEY,
    student_id INT NULL,
    class_id INT NULL,
    subject VARCHAR(32) NOT NULL DEFAULT '语文',
    title VARCHAR(128) NOT NULL DEFAULT '',
    total_score FLOAT NOT NULL DEFAULT 100,
    score FLOAT NULL,
    dims MEDIUMTEXT,
    good MEDIUMTEXT,
    bad MEDIUMTEXT,
    suggestions MEDIUMTEXT,
    summary TEXT,
    content MEDIUMTEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""

# 已有库的增量列（CREATE IF NOT EXISTS 不会补列）：执行失败（列已存在）静默跳过
_MIGRATIONS = [
    "ALTER TABLE grade_items ADD COLUMN q_text TEXT",
    "ALTER TABLE grade_items ADD COLUMN q_clean TEXT",
    "ALTER TABLE grade_items ADD COLUMN img_path VARCHAR(255) NOT NULL DEFAULT ''",
    "ALTER TABLE grade_items ADD COLUMN hidden TINYINT NOT NULL DEFAULT 0",
    "ALTER TABLE grade_records ADD COLUMN manual TINYINT NOT NULL DEFAULT 0",
]


def _connect_kwargs(password: str) -> dict:
    return dict(
        host=os.environ.get("HW_MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("HW_MYSQL_PORT", "3306")),
        user=os.environ.get("HW_MYSQL_USER", "root"),
        password=password,
        charset="utf8mb4",
        connect_timeout=4,
        autocommit=True,
    )


def _discover_password() -> str:
    """用户提供了两个可能的密码，按顺序试探；环境变量优先。"""
    pwd = os.environ.get("HW_MYSQL_PASSWORD")
    if pwd:
        return pwd
    for cand in ("123456", "root"):
        try:
            pymysql.connect(**_connect_kwargs(cand)).close()
            logger.info("MySQL 连接成功（密码使用默认候选之一）")
            return cand
        except pymysql.err.OperationalError:
            continue
    raise RuntimeError("MySQL 连接失败：请用环境变量 HW_MYSQL_PASSWORD 指定密码")


def _new_conn():
    return pymysql.connect(database=_DB_NAME, cursorclass=DictCursor,
                           **_connect_kwargs(_discover_password()))


def _ensure_schema(conn):
    with conn.cursor() as cur:
        for stmt in _SCHEMA.split(";"):
            if stmt.strip():
                cur.execute(stmt)
        for stmt in _MIGRATIONS:
            try:
                cur.execute(stmt)
            except pymysql.err.OperationalError as e:
                if e.args and e.args[0] == 1060:  # Duplicate column
                    continue
                raise


_init_lock = threading.Lock()
_init_done = False


def _init():
    global _init_done
    with _init_lock:
        if _init_done:
            return
        base = pymysql.connect(**_connect_kwargs(_discover_password()))
        try:
            with base.cursor() as cur:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS {_DB_NAME} "
                    "DEFAULT CHARSET utf8mb4 COLLATE utf8mb4_unicode_ci")
        finally:
            base.close()
        conn = _new_conn()
        try:
            _ensure_schema(conn)
        finally:
            conn.close()
        _init_done = True
        logger.info("学习档案库已就绪（%s）", _DB_NAME)


@contextmanager
def get_conn():
    """从池里取连接，异常时废弃重连；用完归还。"""
    _init()
    conn = None
    with _POOL_LOCK:
        if _POOL:
            conn = _POOL.pop()
    if conn is None:
        conn = _new_conn()
    try:
        conn.ping(reconnect=True)
        yield conn
        _POOL.append(conn) if len(_POOL) < _POOL_MAX else conn.close()
    except Exception:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        raise


def query(sql: str, args: tuple = ()) -> list[dict]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall()


def execute(sql: str, args: tuple = ()) -> int:
    """执行写语句，返回 lastrowid（INSERT 时）。"""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.lastrowid


@contextmanager
def transaction():
    """多语句原子写入：一次批改 = 1 条记录 + N 条逐题明细，必须同生同灭。"""
    with get_conn() as conn:
        conn.begin()
        try:
            with conn.cursor() as cur:
                yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def available() -> bool:
    """MySQL 是否可用（不可用时批改主流程不受影响，只是不入档案）。"""
    try:
        _init()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("MySQL 不可用，学习档案功能停用: %s", e)
        return False
