from database.database import get_db


def row_to_dict(row):
    return dict(row) if row is not None else None


def find_user_by_email(email: str):
    db = get_db()
    row = db.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
    return dict(row) if row else None


def find_user_by_id(user_id: int):
    db = get_db()
    row = db.execute(
        """
        SELECT id, full_name, email, role, preferred_accessible_route,
               voice_enabled, high_contrast, created_at, updated_at
        FROM users WHERE id = ?
        """,
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


def create_user(full_name: str, email: str, password_hash: str, role: str = "user") -> int:
    db = get_db()
    cur = db.execute(
        """
        INSERT INTO users (full_name, email, password_hash, role)
        VALUES (?, ?, ?, ?)
        """,
        (full_name.strip(), email.strip().lower(), password_hash, role),
    )
    db.commit()
    return cur.lastrowid


def update_user_preferences(user_id: int, accessible: int, voice: int, high_contrast: int) -> None:
    db = get_db()
    db.execute(
        """
        UPDATE users
        SET preferred_accessible_route = ?, voice_enabled = ?, high_contrast = ?, updated_at = datetime('now')
        WHERE id = ?
        """,
        (int(bool(accessible)), int(bool(voice)), int(bool(high_contrast)), user_id),
    )
    db.commit()
